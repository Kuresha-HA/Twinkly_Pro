"""Asynchronous Twinkly XLED v1 REST API client."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import logging
import os
import time
import uuid
from typing import Any

import aiohttp

from .models import (
    DeviceBrightness,
    DeviceCapabilities,
    DeviceColor,
    DeviceLayout,
    DeviceTimer,
    GestaltInfo,
    LedCoordinate,
    MovieEntry,
    MoviesState,
    MusicState,
    PlaylistState,
    SyncInfo,
    TwinklyDeviceSnapshot,
)

_LOGGER = logging.getLogger(__name__)


class TwinklyError(Exception):
    """Base exception for Twinkly API errors."""

    def __init__(
        self,
        message: str = "",
        *,
        http_status: int | None = None,
        xled_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.xled_code = xled_code

    @property
    def is_unsupported(self) -> bool:
        """Return True if the controller explicitly reported this endpoint/feature as unsupported."""
        return self.http_status in (404, 405, 501) or self.xled_code in (1104,)


class TwinklyConnectionError(TwinklyError):
    """Raised when connection to the Twinkly controller fails."""


class TwinklyAuthError(TwinklyError):
    """Raised when authentication with the Twinkly controller fails."""


class TwinklyClient:
    """Async client for communicating with a Twinkly controller over local HTTP REST."""

    def __init__(
        self,
        host: str,
        session: aiohttp.ClientSession | None = None,
        port: int = 80,
        timeout: float = 8.0,
    ) -> None:
        """Initialize the Twinkly client."""
        self.host = host
        self.port = port
        self.base_url = f"http://{host}:{port}/xled/v1"
        self._session = session
        self._owns_session = session is None
        self._timeout = aiohttp.ClientTimeout(total=timeout)

        self._auth_token: str | None = None
        self._raw_token: bytes | None = None
        self._auth_lock = asyncio.Lock()

        # Cached static or semi-static data
        self._cached_gestalt: GestaltInfo | None = None
        self._cached_fw_version: str | None = None
        self._cached_layout: DeviceLayout | None = None
        self._cached_movies: MoviesState = MoviesState()
        self._cached_playlist: PlaylistState = PlaylistState()
        self._cached_music: MusicState = MusicState()
        self._cached_timer: DeviceTimer = DeviceTimer()
        self._last_catalog_refresh: float = 0.0
        self._catalog_refresh_interval: float = 60.0
        self._probed_features: dict[str, bool] = {}
        self._software_sync: SyncInfo = SyncInfo()

    @property
    def raw_token(self) -> bytes | None:
        """Return the raw 8-byte decoded authentication token for UDP RT packets."""
        return self._raw_token

    @property
    def auth_token(self) -> str | None:
        """Return the base64 authentication token string."""
        return self._auth_token

    async def _ensure_session(self) -> aiohttp.ClientSession:
        """Ensure an aiohttp ClientSession exists."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout)
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        """Close the underlying HTTP session if owned by this client."""
        if self._owns_session and self._session and not self._session.closed:
            await self._session.close()

    def _clear_tokens(self) -> None:
        """Clear cached authentication tokens."""
        self._auth_token = None
        self._raw_token = None

    async def authenticate(self, _failed_token: str | None = None) -> str:
        """Perform challenge-response login and verification against /xled/v1/login."""
        async with self._auth_lock:
            # If another concurrent coroutine already refreshed the token since `_failed_token`, reuse it
            if (
                _failed_token is not None
                and self._auth_token is not None
                and self._auth_token != _failed_token
            ):
                return self._auth_token

            self._clear_tokens()
            session = await self._ensure_session()
            challenge_bytes = os.urandom(32)
            challenge_b64 = base64.b64encode(challenge_bytes).decode("ascii")

            try:
                async with session.post(
                    f"{self.base_url}/login",
                    json={"challenge": challenge_b64},
                    timeout=self._timeout,
                ) as resp:
                    if resp.status != 200:
                        raise TwinklyAuthError(
                            f"Login failed on {self.host} with HTTP {resp.status}",
                            http_status=resp.status,
                        )
                    data = await resp.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise TwinklyConnectionError(
                    f"Cannot connect to Twinkly at {self.host}: {err}"
                ) from err

            if not isinstance(data, dict) or data.get("code", 1000) != 1000:
                code = data.get("code") if isinstance(data, dict) else None
                raise TwinklyAuthError(
                    f"Login rejected by {self.host}: {data}",
                    xled_code=code if isinstance(code, int) else None,
                )

            token = data.get("authentication_token")
            if not token:
                raise TwinklyAuthError(
                    f"No authentication_token returned by {self.host}: {data}"
                )

            candidate_token = str(token)
            try:
                candidate_raw = base64.b64decode(candidate_token)
            except Exception:
                candidate_raw = candidate_token.encode("utf-8")[:8].ljust(8, b"\x00")

            challenge_response = data.get("challenge-response")
            verify_payload: dict[str, Any] = {}
            if challenge_response:
                verify_payload["challenge-response"] = challenge_response

            try:
                async with session.post(
                    f"{self.base_url}/verify",
                    headers={"X-Auth-Token": candidate_token},
                    json=verify_payload,
                    timeout=self._timeout,
                ) as verify_resp:
                    if verify_resp.status != 200:
                        self._clear_tokens()
                        raise TwinklyAuthError(
                            f"Token verification failed on {self.host} with HTTP {verify_resp.status}",
                            http_status=verify_resp.status,
                        )
                    try:
                        verify_data = await verify_resp.json(content_type=None)
                    except Exception:
                        verify_data = {"code": 1000}
                    if isinstance(verify_data, dict):
                        v_code = verify_data.get("code", 1000)
                        if v_code != 1000:
                            self._clear_tokens()
                            raise TwinklyAuthError(
                                f"Token verification rejected on {self.host} with XLED code {v_code}",
                                xled_code=v_code if isinstance(v_code, int) else None,
                            )
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                self._clear_tokens()
                raise TwinklyConnectionError(
                    f"Failed during token verification on {self.host}: {err}"
                ) from err

            self._auth_token = candidate_token
            self._raw_token = candidate_raw
            return self._auth_token

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        json_data: dict[str, Any] | None = None,
        raw_data: bytes | None = None,
        content_type: str | None = None,
        authenticated: bool = True,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        """Execute an HTTP request against the Twinkly device."""
        session = await self._ensure_session()
        if authenticated and not self._auth_token:
            await self.authenticate()

        used_token = self._auth_token if authenticated else None
        headers: dict[str, str] = {}
        if authenticated and used_token:
            headers["X-Auth-Token"] = used_token
        if content_type:
            headers["Content-Type"] = content_type

        url = f"{self.base_url}/{endpoint.lstrip('/')}"

        try:
            async with session.request(
                method,
                url,
                headers=headers,
                json=json_data,
                data=raw_data,
                timeout=self._timeout,
            ) as resp:
                if resp.status == 401 and authenticated:
                    if retry_auth:
                        _LOGGER.debug(
                            "Token expired (HTTP 401) on %s, re-authenticating", self.host
                        )
                        await self.authenticate(_failed_token=used_token)
                        return await self._request(
                            method,
                            endpoint,
                            json_data=json_data,
                            raw_data=raw_data,
                            content_type=content_type,
                            authenticated=authenticated,
                            retry_auth=False,
                        )
                    self._clear_tokens()
                    raise TwinklyAuthError(
                        f"HTTP 401 Unauthorized on {method} {endpoint} ({self.host})",
                        http_status=401,
                    )

                if resp.status == 403 and authenticated:
                    self._clear_tokens()
                    raise TwinklyAuthError(
                        f"HTTP 403 Forbidden on {method} {endpoint} ({self.host})",
                        http_status=403,
                    )

                if resp.status >= 400:
                    text = await resp.text()
                    raise TwinklyError(
                        f"HTTP {resp.status} on {method} {endpoint} ({self.host}): {text}",
                        http_status=resp.status,
                    )

                try:
                    result = await resp.json(content_type=None)
                except Exception:
                    raw_text = (await resp.text()).strip()
                    if not raw_text:
                        return {"code": 1000}
                    raise TwinklyError(
                        f"Invalid JSON response on {method} {endpoint} ({self.host}): {raw_text[:200]}",
                        http_status=resp.status,
                    )

                if isinstance(result, dict):
                    code = result.get("code", 1000)
                    if code == 1101 and authenticated:
                        if retry_auth:
                            # Invalid token error code in XLED body (pre-execution rejection)
                            await self.authenticate(_failed_token=used_token)
                            return await self._request(
                                method,
                                endpoint,
                                json_data=json_data,
                                raw_data=raw_data,
                                content_type=content_type,
                                authenticated=authenticated,
                                retry_auth=False,
                            )
                        self._clear_tokens()
                        raise TwinklyAuthError(
                            f"XLED 1101 Invalid Token on {method} {endpoint} ({self.host})",
                            xled_code=1101,
                        )
                    return result
                return {"code": 1000, "data": result}

        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise TwinklyConnectionError(
                f"Request {method} {endpoint} failed on {self.host}: {err}"
            ) from err

    # -------------------------------------------------------------------------
    # Device identity & metadata
    # -------------------------------------------------------------------------

    async def get_gestalt(self, force_refresh: bool = False) -> GestaltInfo:
        """Fetch hardware and LED configuration from /xled/v1/gestalt."""
        if self._cached_gestalt is not None and not force_refresh:
            return self._cached_gestalt
        data = await self._request("GET", "gestalt", authenticated=False)
        self._cached_gestalt = GestaltInfo.from_dict(data)
        return self._cached_gestalt

    async def get_firmware_version(self, force_refresh: bool = False) -> str:
        """Fetch firmware version string from /xled/v1/fw/version."""
        if self._cached_fw_version is not None and not force_refresh:
            return self._cached_fw_version
        try:
            data = await self._request("GET", "fw/version", authenticated=False)
            self._cached_fw_version = str(data.get("version", "0.0.0"))
            return self._cached_fw_version
        except TwinklyError:
            return "unknown"

    async def set_device_name(self, name: str) -> None:
        """Update the friendly device name stored on the controller."""
        await self._request("POST", "device_name", json_data={"name": name[:32]})
        if self._cached_gestalt:
            self._cached_gestalt.device_name = name[:32]

    # -------------------------------------------------------------------------
    # Operating mode, brightness, and static color
    # -------------------------------------------------------------------------

    async def get_mode(self) -> str:
        """Get current operating mode (off, color, movie, playlist, music, rt, demo)."""
        try:
            data = await self._request("GET", "led/mode")
            return str(data.get("mode", "off")).lower()
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            # Twinkly Music dongle (TMD01USB) does not have /xled/v1/led/mode
            if (
                self._cached_gestalt
                and self._cached_gestalt.is_music_dongle
                and err.is_unsupported
            ):
                return "music"
            raise

    async def set_mode(self, mode: str, effect_id: int | None = None) -> None:
        """Set device operating mode."""
        payload: dict[str, Any] = {"mode": mode.lower()}
        if effect_id is not None:
            payload["effect_id"] = effect_id
        await self._request("POST", "led/mode", json_data=payload)

    async def turn_off(self) -> None:
        """Turn off the Twinkly lights."""
        await self.set_mode("off")

    async def get_brightness(self) -> DeviceBrightness:
        """Get current master brightness."""
        try:
            data = await self._request("GET", "led/out/brightness")
            if data.get("code", 1000) != 1000:
                self._probed_features["supports_brightness"] = False
                return DeviceBrightness(enabled=True, value=100)
            self._probed_features["supports_brightness"] = True
            return DeviceBrightness.from_dict(data)
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                self._probed_features["supports_brightness"] = False
                return DeviceBrightness(enabled=True, value=100)
            raise

    async def set_brightness(self, value: int, enabled: bool = True) -> None:
        """Set master brightness (0-100)."""
        clamped = max(0, min(100, int(value)))
        await self._request(
            "POST",
            "led/out/brightness",
            json_data={
                "mode": "enabled" if enabled else "disabled",
                "type": "A",
                "value": clamped,
            },
        )

    async def get_color(self) -> DeviceColor:
        """Get static color settings."""
        try:
            data = await self._request("GET", "led/color")
            if data.get("code", 1000) != 1000:
                self._probed_features["supports_color_mode"] = False
                return DeviceColor()
            self._probed_features["supports_color_mode"] = True
            return DeviceColor.from_dict(data)
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                self._probed_features["supports_color_mode"] = False
                return DeviceColor()
            raise

    async def set_color(
        self,
        red: int,
        green: int,
        blue: int,
        white: int | None = None,
        switch_to_color_mode: bool = True,
    ) -> None:
        """Set static RGB or RGBW color on the device."""
        payload: dict[str, int] = {
            "red": max(0, min(255, int(red))),
            "green": max(0, min(255, int(green))),
            "blue": max(0, min(255, int(blue))),
        }
        if white is not None:
            payload["white"] = max(0, min(255, int(white)))
        await self._request("POST", "led/color", json_data=payload)
        if switch_to_color_mode:
            await self.set_mode("color")

    # -------------------------------------------------------------------------
    # Group synchronization (Master / Slave)
    # -------------------------------------------------------------------------

    async def get_sync(self) -> SyncInfo:
        """Fetch group sync configuration from /xled/v1/sync (with software fallback ONLY when unsupported)."""
        try:
            data = await self._request("GET", "sync")
            if data.get("code", 1000) != 1000:
                return self._software_sync
            self._probed_features["supports_sync_group"] = True
            self._software_sync = SyncInfo.from_dict(data)
            return self._software_sync
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                return self._software_sync
            raise

    async def set_sync(
        self,
        mode: str = "none",
        group_uid: str = "",
        master_uid: str = "",
        slave_id: int = 0,
        compat_mode: int = 0,
    ) -> None:
        """Configure device group synchronization role (none, master, slave)."""
        mode_clean = mode.lower()
        effective_group_uid = (
            (group_uid or uuid.uuid4().hex)
            if mode_clean == "master"
            else (group_uid if mode_clean == "slave" else "")
        )
        new_sync = SyncInfo(
            mode=mode_clean,
            group_uid=effective_group_uid,
            master_uid=master_uid if mode_clean == "slave" else "",
            slave_id=slave_id if mode_clean == "slave" else 0,
            compat_mode=compat_mode,
        )
        sync_payload: dict[str, Any] = {"mode": mode_clean}
        if mode_clean == "master":
            sync_payload["group_uid"] = effective_group_uid
            sync_payload["compat_mode"] = compat_mode
        elif mode_clean == "slave":
            sync_payload["group_uid"] = effective_group_uid
            if master_uid:
                sync_payload["master_uid"] = master_uid
            sync_payload["slave_id"] = slave_id
            sync_payload["compat_mode"] = compat_mode

        try:
            await self._request("POST", "sync", json_data={"sync": sync_payload})
            self._software_sync = new_sync
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                # Hardware without HTTP /xled/v1/sync participates via coordinator software routing
                self._software_sync = new_sync
                return
            raise

    # -------------------------------------------------------------------------
    # Spatial Layout (2D / 3D coordinates)
    # -------------------------------------------------------------------------

    async def get_layout(self, force_refresh: bool = False) -> DeviceLayout:
        """Fetch full 2D/3D spatial layout of LEDs from /xled/v1/led/layout/full."""
        if (
            self._cached_layout is not None
            and not force_refresh
            and not self._cached_layout.synthesized
        ):
            return self._cached_layout
        gestalt = await self.get_gestalt()
        try:
            data = await self._request("GET", "led/layout/full")
            layout = DeviceLayout.from_dict(
                data,
                fallback_led_count=gestalt.number_of_led,
                product_code=gestalt.product_code,
                device_name=gestalt.device_name,
            )
            if not layout.synthesized:
                self._cached_layout = layout
            return layout
        except TwinklyError:
            coords, default_src = DeviceLayout.create_default_coordinates(
                gestalt.number_of_led,
                product_code=gestalt.product_code,
                device_name=gestalt.device_name,
            )
            return DeviceLayout(
                source=default_src,
                synthesized=True,
                coordinates=coords,
            )

    async def upload_layout(
        self,
        coordinates: list[LedCoordinate],
        source: str = "3d",
        synthesized: bool = False,
    ) -> None:
        """Upload custom 2D/3D spatial layout coordinates to the controller."""
        payload = {
            "source": source,
            "synthesized": synthesized,
            "uuid": str(uuid.uuid4()),
            "aspectXY": 0,
            "aspectXZ": 0,
            "coordinates": [c.to_dict() for c in coordinates],
        }
        await self._request("POST", "led/layout/full", json_data=payload)
        self._cached_layout = DeviceLayout.from_dict(payload)

    # -------------------------------------------------------------------------
    # Movies (Effects stored in flash memory)
    # -------------------------------------------------------------------------

    async def get_movies_state(self) -> MoviesState:
        """Fetch stored movies list and active movie."""
        try:
            movies_data = await self._request("GET", "movies")
            if movies_data.get("code", 1000) != 1000:
                self._probed_features["supports_multi_movies"] = False
                return MoviesState()
            self._probed_features["supports_multi_movies"] = True
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                self._probed_features["supports_multi_movies"] = False
                return MoviesState()
            raise

        current_data: dict[str, Any] | None = None
        try:
            current_data = await self._request("GET", "movies/current")
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError:
            pass

        return MoviesState.from_dict(movies_data, current_data)

    async def set_current_movie(self, movie_id: int, switch_mode: bool = True) -> None:
        """Select a movie by ID and optionally switch to movie mode."""
        await self._request("POST", "movies/current", json_data={"id": int(movie_id)})
        if switch_mode:
            await self.set_mode("movie")

    async def upload_movie(
        self,
        name: str,
        raw_frames: bytes,
        frames_number: int,
        fps: int = 20,
        leds_per_frame: int | None = None,
        descriptor_type: str | None = None,
        unique_id: str | None = None,
        activate: bool = True,
    ) -> int:
        """Upload a compiled binary movie into the controller's flash memory."""
        gestalt = await self.get_gestalt()
        if leds_per_frame is None:
            leds_per_frame = gestalt.number_of_led
        if descriptor_type is None:
            descriptor_type = (
                "rgbw_raw" if gestalt.led_profile == "RGBW" else "rgb_raw"
            )
        movie_uid = unique_id or str(uuid.uuid4())

        # Ensure a fresh/valid token upfront so binary POST chunks never need mid-sequence auth retry
        if not self._auth_token:
            await self.authenticate()

        is_gen1 = gestalt.fw_family.upper().strip() in ("A", "B", "C", "D")
        use_gen1_fallback = is_gen1
        new_movie_id = 0

        if not is_gen1:
            meta_payload = {
                "name": name[:32],
                "unique_id": movie_uid,
                "descriptor_type": descriptor_type,
                "leds_per_frame": int(leds_per_frame),
                "frames_number": int(frames_number),
                "fps": int(fps),
            }
            new_movie_id: int | None = None
            try:
                meta_resp = await self._request(
                    "POST", "movies/new", json_data=meta_payload
                )
                if isinstance(meta_resp, dict) and meta_resp.get("id") is not None:
                    new_movie_id = int(meta_resp["id"])
            except (TwinklyConnectionError, TwinklyAuthError):
                raise
            except TwinklyError as err:
                if err.is_unsupported:
                    use_gen1_fallback = True
                else:
                    raise

            if not use_gen1_fallback:
                # Step 2: Upload raw binary buffer without blindly retrying a half-written stream
                await self._request(
                    "POST",
                    "movies/full",
                    raw_data=raw_frames,
                    content_type="application/octet-stream",
                    retry_auth=False,
                )

        if use_gen1_fallback:
            await self._request(
                "POST",
                "led/movie/full",
                raw_data=raw_frames,
                content_type="application/octet-stream",
                retry_auth=False,
            )
            await self._request(
                "POST",
                "led/movie/config",
                json_data={
                    "frame_delay": int(1000 / max(1, fps)),
                    "leds_number": int(leds_per_frame),
                    "frames_number": int(frames_number),
                },
            )
            new_movie_id = 0

        self._last_catalog_refresh = 0.0

        if activate:
            if new_movie_id is not None:
                try:
                    await self.set_current_movie(new_movie_id, switch_mode=True)
                except TwinklyError:
                    await self.set_mode("movie")
            else:
                await self.set_mode("movie")

        return new_movie_id if new_movie_id is not None else 0

    async def delete_all_movies(self) -> None:
        """Delete all movies from controller flash memory (frees up space)."""
        await self.turn_off()
        await self._request("DELETE", "movies", retry_auth=False)
        self._last_catalog_refresh = 0.0

    # -------------------------------------------------------------------------
    # Playlist management
    # -------------------------------------------------------------------------

    async def get_playlist_state(
        self, movies: list[MovieEntry] | None = None
    ) -> PlaylistState:
        """Fetch playlist entries and currently playing item."""
        try:
            playlist_data = await self._request("GET", "playlist")
            if playlist_data.get("code", 1000) != 1000:
                self._probed_features["supports_playlists"] = False
                return PlaylistState()
            self._probed_features["supports_playlists"] = True
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                self._probed_features["supports_playlists"] = False
                return PlaylistState()
            raise

        current_data: dict[str, Any] | None = None
        try:
            current_data = await self._request("GET", "playlist/current")
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError:
            pass

        return PlaylistState.from_dict(playlist_data, current_data, movies=movies)

    async def set_playlist(
        self,
        entries: list[dict[str, Any]],
        activate: bool = True,
    ) -> None:
        """Write a new playlist to the controller.

        Each entry in `entries` should contain:
        `{"unique_id": "<movie_unique_id>", "duration": <seconds>}`
        """
        clean_entries = [
            {
                "unique_id": str(item["unique_id"]),
                "duration": max(1, min(3600, int(item.get("duration", 30)))),
            }
            for item in entries
            if item.get("unique_id")
        ]
        await self._request(
            "POST", "playlist", json_data={"entries": clean_entries}
        )
        self._last_catalog_refresh = 0.0
        if activate and clean_entries:
            await self.set_mode("playlist")

    async def delete_playlist(self) -> None:
        """Clear the playlist on the controller."""
        await self._request("DELETE", "playlist", retry_auth=False)
        self._last_catalog_refresh = 0.0

    async def set_current_playlist_item(self, item_id: int) -> None:
        """Jump to a specific playlist entry by index/ID."""
        await self._request(
            "POST", "playlist/current", json_data={"id": int(item_id)}
        )
        await self.set_mode("playlist")

    # -------------------------------------------------------------------------
    # Twinkly Music & reactive sound control
    # -------------------------------------------------------------------------

    async def get_music_state(self, require_online: bool = False) -> MusicState:
        """Fetch Twinkly Music settings and available drivers."""
        enabled_data: dict[str, Any] | None = None
        drivers_data: dict[str, Any] | None = None
        current_driver_data: dict[str, Any] | None = None
        driversets_data: dict[str, Any] | None = None
        current_driverset_data: dict[str, Any] | None = None

        try:
            enabled_data = await self._request("GET", "music/enabled")
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if not err.is_unsupported and require_online:
                raise

        try:
            drivers_data = await self._request("GET", "music/drivers")
            if drivers_data.get("code", 1000) == 1000:
                self._probed_features["supports_music_reactive"] = True
            else:
                self._probed_features["supports_music_reactive"] = False
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                self._probed_features["supports_music_reactive"] = False
            elif require_online:
                raise

        try:
            driversets_data = await self._request("GET", "music/drivers/sets")
            if driversets_data.get("code", 1000) == 1000:
                self._probed_features["supports_music_reactive"] = True
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError:
            pass

        try:
            current_driver_data = await self._request("GET", "music/drivers/current")
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError:
            pass

        try:
            current_driverset_data = await self._request("GET", "music/drivers/sets/current")
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError:
            pass

        return MusicState.from_dict(
            enabled_data=enabled_data,
            drivers_data=drivers_data,
            current_driver_data=current_driver_data,
            driversets_data=driversets_data,
            current_driverset_data=current_driverset_data,
        )

    async def set_music_enabled(self, enabled: bool = True) -> None:
        """Enable or disable music reactivity on the controller."""
        try:
            await self._request(
                "POST",
                "music/enabled",
                json_data={"enabled": 1 if enabled else 0},
            )
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if not err.is_unsupported:
                raise
        if enabled:
            await self.set_mode("music")

    async def set_music_driver(
        self,
        driver_id: int | None = None,
        unique_id: str | None = None,
        activate_music_mode: bool = True,
    ) -> None:
        """Select a music driver / preset."""
        payload: dict[str, Any] = {}
        if unique_id:
            payload["unique_id"] = unique_id
        if driver_id is not None:
            payload["id"] = int(driver_id)
            payload["handle"] = int(driver_id)
        await self._request("POST", "music/drivers/current", json_data=payload)
        self._last_catalog_refresh = 0.0
        if activate_music_mode:
            await self.set_music_enabled(True)

    async def set_music_driverset(
        self,
        driverset_id: int,
        activate_music_mode: bool = True,
    ) -> None:
        """Select a music mood / driverset (e.g. Dance, Classic, Ambient)."""
        await self._request(
            "POST",
            "music/drivers/sets/current",
            json_data={"driverset_id": int(driverset_id)},
        )
        self._last_catalog_refresh = 0.0
        if activate_music_mode:
            await self.set_music_enabled(True)

    async def set_music_auto_mode(self, enabled: bool = True) -> None:
        """Enable or disable automatic/random music driver cycling."""
        payload: dict[str, Any] = {
            "enabled": 1,
            "mode": "auto" if enabled else "manual",
            "auto_mode": "on" if enabled else "off",
        }
        try:
            await self._request("POST", "music/enabled", json_data=payload)
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                await self.set_music_enabled(True)
                return
            raise
        self._last_catalog_refresh = 0.0

    async def next_music_driver(self) -> None:
        """Skip to the next music driver."""
        await self._request("POST", "music/drivers/next", json_data={})
        self._last_catalog_refresh = 0.0

    async def set_music_sensitivity(self, sensitivity: int) -> None:
        """Set microphone sensitivity (0..100%) on Twinkly Music dongle."""
        clamped = max(0, min(100, int(sensitivity)))
        try:
            await self._request(
                "POST",
                "music/sensitivity",
                json_data={"sensitivity": clamped},
            )
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if not err.is_unsupported:
                raise

    # -------------------------------------------------------------------------
    # Hardware schedule timer (/xled/v1/timer)
    # -------------------------------------------------------------------------

    async def get_timer(self) -> DeviceTimer:
        """Fetch hardware on/off timer from /xled/v1/timer."""
        try:
            data = await self._request("GET", "timer")
            if data.get("code", 1000) != 1000:
                return DeviceTimer()
            return DeviceTimer.from_dict(data)
        except (TwinklyConnectionError, TwinklyAuthError):
            raise
        except TwinklyError as err:
            if err.is_unsupported:
                return DeviceTimer()
            raise

    async def set_timer(
        self,
        time_on: int,
        time_off: int,
        time_now: int | None = None,
    ) -> None:
        """Set hardware on/off timer (seconds since local midnight, or -1 to disable)."""
        if time_now is None:
            now_dt = datetime.now()
            effective_now = now_dt.hour * 3600 + now_dt.minute * 60 + now_dt.second
        else:
            effective_now = max(0, min(86399, int(time_now)))

        def _norm_t(val: int) -> int:
            iv = int(val)
            if iv < 0:
                return -1
            return max(0, min(86399, iv))

        payload = {
            "time_now": effective_now,
            "time_on": _norm_t(time_on),
            "time_off": _norm_t(time_off),
        }
        await self._request("POST", "timer", json_data=payload)
        self._cached_timer = DeviceTimer(
            time_now=payload["time_now"],
            time_on=payload["time_on"],
            time_off=payload["time_off"],
        )
        self._last_catalog_refresh = 0.0

    # -------------------------------------------------------------------------
    # Full device snapshot for DataUpdateCoordinator
    # -------------------------------------------------------------------------

    async def fetch_full_snapshot(
        self,
        include_layout: bool = False,
        force_catalog_refresh: bool = False,
    ) -> TwinklyDeviceSnapshot:
        """Gather a complete snapshot of the device state and compute DeviceCapabilities."""
        gestalt = await self.get_gestalt()
        fw_version = await self.get_firmware_version()

        if gestalt.is_music_dongle:
            music = await self.get_music_state(require_online=True)
            caps = DeviceCapabilities.from_gestalt(gestalt)
            return TwinklyDeviceSnapshot(
                host=self.host,
                gestalt=gestalt,
                fw_version=fw_version,
                mode="music" if (music.enabled or music.active) else "off",
                music=music,
                capabilities=caps,
                online=True,
            )

        now = time.monotonic()
        refresh_catalogs = (
            force_catalog_refresh
            or self._last_catalog_refresh == 0.0
            or (now - self._last_catalog_refresh) >= self._catalog_refresh_interval
        )

        # Always poll live operational state (raises TwinklyConnectionError/AuthError if unreachable)
        mode_task = self.get_mode()
        brightness_task = self.get_brightness()
        color_task = self.get_color()
        sync_task = self.get_sync()

        if refresh_catalogs:
            (
                mode,
                brightness,
                color,
                sync,
                movies,
                music,
                timer,
            ) = await asyncio.gather(
                mode_task,
                brightness_task,
                color_task,
                sync_task,
                self.get_movies_state(),
                self.get_music_state(),
                self.get_timer(),
            )
            playlist = await self.get_playlist_state(movies=movies.movies)
            self._cached_movies = movies
            self._cached_music = music
            self._cached_playlist = playlist
            self._cached_timer = timer
            self._last_catalog_refresh = now
        else:
            mode, brightness, color, sync = await asyncio.gather(
                mode_task,
                brightness_task,
                color_task,
                sync_task,
            )
            movies = self._cached_movies
            music = self._cached_music
            playlist = self._cached_playlist
            timer = self._cached_timer

        layout = await self.get_layout(force_refresh=include_layout)
        caps = DeviceCapabilities.from_gestalt(gestalt, probed=self._probed_features)

        return TwinklyDeviceSnapshot(
            host=self.host,
            gestalt=gestalt,
            fw_version=fw_version,
            mode=mode,
            brightness=brightness,
            color=color,
            sync=sync,
            movies=movies,
            playlist=playlist,
            music=music,
            timer=timer,
            layout=layout,
            capabilities=caps,
            online=True,
        )
