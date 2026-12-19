"""DataUpdateCoordinator for Twinkly Pro devices with Master/Slave group routing and Cloud offline resilience."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    BUILTIN_EFFECT_PRESETS,
    CONF_DEVICE_NAME,
    CONF_DEVICES,
    CONF_GROUP_UID,
    CONF_HOST,
    CONF_LED_PROFILE,
    CONF_MAC,
    CONF_NUM_LEDS,
    CONF_PRODUCT_CODE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .twinkly_client import (
    DeviceCapabilities,
    DeviceLayout,
    GestaltInfo,
    SyncInfo,
    TwinklyClient,
    TwinklyDeviceSnapshot,
    TwinklyError,
    TwinklyMovieCache,
    TwinklyRealtimeStreamer,
    async_discover_lan_hosts,
    async_probe_discovered_host,
    compile_procedural_movie,
    compute_layout_hash,
    normalize_fit_mode,
    validate_effect_params,
)

_LOGGER = logging.getLogger(__name__)
_LAN_DISCOVERY_COOLDOWN = 120.0  # seconds between UDP broadcast retries for offline devices


def get_entry_coordinators(
    hass: HomeAssistant, entry: ConfigEntry
) -> list[TwinklyProCoordinator]:
    """Return all TwinklyProCoordinators associated with a ConfigEntry."""
    domain_data = hass.data.get(DOMAIN, {})
    entry_coords = domain_data.get("entry_coordinators", {}).get(entry.entry_id)
    if isinstance(entry_coords, list):
        return entry_coords
    single = domain_data.get("coordinators", {}).get(entry.entry_id)
    return [single] if single else []


class TwinklyProCoordinator(DataUpdateCoordinator[TwinklyDeviceSnapshot]):
    """Coordinator managing polling, RT streaming, and Master/Slave routing for a Twinkly device."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        host: str,
        device_config: dict[str, Any] | None = None,
        coord_id: str | None = None,
    ) -> None:
        """Initialize the Twinkly Pro coordinator."""
        self.entry = entry
        self.host = host
        self.device_config: dict[str, Any] = (
            dict(device_config) if device_config is not None else dict(entry.data)
        )
        raw_id = (
            coord_id
            or self.device_config.get(CONF_MAC)
            or host
            or entry.unique_id
            or entry.entry_id
        )
        self.coord_id: str = str(raw_id).lower()
        session = async_get_clientsession(hass)
        self.client = TwinklyClient(host=host or "127.0.0.1", session=session)
        self.streamer = TwinklyRealtimeStreamer(self.client)
        self._cmd_lock = asyncio.Lock()
        self._last_lan_discovery: float = 0.0
        self._force_catalog_refresh: bool = False
        self.last_error: str | None = None

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.coord_id}",
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )

    @property
    def capabilities(self) -> DeviceCapabilities:
        """Return the hardware & firmware capability matrix for this device."""
        if self.data is not None:
            return self.data.capabilities
        d = self.device_config
        gestalt = GestaltInfo.from_dict(
            {
                "product_code": d.get(CONF_PRODUCT_CODE, ""),
                "led_profile": d.get(CONF_LED_PROFILE, "RGB"),
                "number_of_led": d.get(CONF_NUM_LEDS, 0),
                "device_name": d.get(CONF_DEVICE_NAME, "Twinkly"),
                "mac": d.get(CONF_MAC, ""),
            }
        )
        return DeviceCapabilities.from_gestalt(gestalt)

    @property
    def is_music_dongle(self) -> bool:
        """Return True if this coordinator manages a Twinkly Music USB dongle (TMD01USB)."""
        return self.capabilities.device_category == "music_dongle"

    def _build_offline_snapshot(self) -> TwinklyDeviceSnapshot:
        """Build a fallback snapshot from ConfigEntry metadata when a Cloud device is unplugged/offline."""
        d = self.device_config
        leds = int(d.get(CONF_NUM_LEDS, 0))
        pcode = str(d.get(CONF_PRODUCT_CODE, ""))
        profile = str(d.get(CONF_LED_PROFILE, "RGB"))
        name = str(d.get(CONF_DEVICE_NAME, "Twinkly"))
        mac = str(d.get(CONF_MAC, ""))
        group_uid = str(d.get(CONF_GROUP_UID, ""))
        is_music = pcode.upper().startswith("TMD") or profile.upper() == "MUSIC"

        gestalt = GestaltInfo(
            product_name="Twinkly Music" if is_music else "Twinkly",
            product_code=pcode,
            fw_family="M" if is_music else "G",
            device_name=name,
            mac=mac,
            uuid=mac or self.coord_id,
            number_of_led=leds,
            led_profile="MUSIC" if is_music else profile,
            bytes_per_led=4 if profile == "RGBW" else 3,
        )
        sync = SyncInfo(
            mode="none",
            group_uid=group_uid,
        )
        saved_layout = self._get_saved_layout(mac or self.coord_id)
        if saved_layout is not None:
            layout = saved_layout
        elif leds > 0:
            coords, default_src = DeviceLayout.create_default_coordinates(
                leds, product_code=pcode, device_name=name
            )
            layout = DeviceLayout(
                source=default_src,
                synthesized=True,
                coordinates=coords,
            )
        else:
            layout = DeviceLayout(source="2d", synthesized=True, coordinates=[])
        return TwinklyDeviceSnapshot(
            host=self.host,
            gestalt=gestalt,
            fw_version="offline",
            mode="off",
            sync=sync,
            layout=layout,
            capabilities=DeviceCapabilities.from_gestalt(gestalt),
            online=False,
        )

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for this Twinkly controller or Music dongle."""
        snap = self.data
        mac = (
            snap.gestalt.mac
            if snap and snap.gestalt.mac
            else self.device_config.get(CONF_MAC, self.coord_id)
        )
        name = (
            snap.gestalt.device_name
            if snap and snap.gestalt.device_name
            else self.device_config.get(CONF_DEVICE_NAME, f"Twinkly ({self.host})")
        )
        if snap and snap.gestalt.is_music_dongle:
            model = f"Twinkly Music Dongle ({snap.gestalt.product_code or 'TMD01USB'})"
        elif snap:
            model = f"{snap.gestalt.product_code or 'Twinkly'} ({snap.gestalt.number_of_led} {snap.gestalt.led_profile})"
        else:
            model = "Twinkly Smart LED"

        sw_version = snap.fw_version if snap else "unknown"
        scene_area = self.device_config.get("scene_name") or None
        config_url = f"http://{self.host}" if self.host else None

        return DeviceInfo(
            identifiers={(DOMAIN, str(mac).lower())},
            name=name,
            manufacturer="Twinkly (Ledworks)",
            model=model,
            sw_version=sw_version,
            suggested_area=scene_area,
            configuration_url=config_url,
        )

    def get_target_coordinator(self, strict: bool = False) -> TwinklyProCoordinator:
        """Return the Master coordinator if this device is a Slave in a synced group."""
        if not self.data or not self.data.sync.is_slave:
            return self

        group_uid = self.data.sync.group_uid
        master_uid = self.data.sync.master_uid
        domain_data: dict[str, Any] = self.hass.data.get(DOMAIN, {})
        coordinators: dict[str, TwinklyProCoordinator] = domain_data.get(
            "coordinators", {}
        )

        for other in coordinators.values():
            if other is self or not other.data:
                continue
            is_match = (
                bool(master_uid) and other.data.gestalt.uuid == master_uid
            ) or (
                bool(group_uid)
                and other.data.sync.group_uid == group_uid
                and other.data.sync.is_master
            )
            if is_match:
                if strict and not other.data.online:
                    raise TwinklyError(
                        f"Master controller '{other.data.gestalt.device_name}' is offline"
                    )
                return other

        if strict:
            raise TwinklyError(
                "Master controller for this sync group is missing or unavailable"
            )
        return self

    async def _async_try_resolve_missing_host(self) -> bool:
        """Attempt to find local IP via UDP 5555 broadcast (rate-limited, strictly matched by MAC/UUID)."""
        now = time.monotonic()
        if self._last_lan_discovery and (now - self._last_lan_discovery) < _LAN_DISCOVERY_COOLDOWN:
            return False
        self._last_lan_discovery = now

        target_mac = str(self.device_config.get(CONF_MAC, "")).lower().strip()
        target_uuid = (
            self.data.gestalt.uuid.lower().strip()
            if self.data and self.data.gestalt.uuid
            else ""
        )
        if not target_mac and not target_uuid:
            return False

        lan_hosts = await async_discover_lan_hosts(timeout=1.0)
        session = async_get_clientsession(self.hass)

        for ip in lan_hosts:
            probed = await async_probe_discovered_host(ip, session=session)
            if not probed:
                continue
            mac_match = bool(target_mac) and probed.unique_id == target_mac
            uuid_match = bool(target_uuid) and probed.uuid.lower().strip() == target_uuid
            if mac_match or uuid_match:
                await self.async_update_host(ip)
                return True
        return False

    def _apply_new_host(self, new_host: str) -> None:
        """Update client, host config, and ConfigEntry data after old streamer is closed."""
        self.host = new_host
        self.device_config[CONF_HOST] = new_host
        session = async_get_clientsession(self.hass)
        self.client = TwinklyClient(host=new_host, session=session)
        self.streamer = TwinklyRealtimeStreamer(self.client)
        new_data = dict(self.entry.data)
        if isinstance(new_data.get(CONF_DEVICES), list):
            updated_list = []
            for item in new_data[CONF_DEVICES]:
                if isinstance(item, dict) and str(item.get(CONF_MAC, "")).lower() == str(
                    self.device_config.get(CONF_MAC, "")
                ).lower():
                    item = {**item, CONF_HOST: new_host}
                updated_list.append(item)
            new_data[CONF_DEVICES] = updated_list
        else:
            new_data[CONF_HOST] = new_host
        self.hass.config_entries.async_update_entry(self.entry, data=new_data)

    def update_host(self, new_host: str) -> None:
        """Update device IP address synchronously (safely closing previous streamer/socket)."""
        if not new_host or new_host == self.host:
            return
        self.streamer.close_sync()
        self._apply_new_host(new_host)

    async def async_update_host(self, new_host: str) -> None:
        """Update device IP address asynchronously after gracefully stopping active RT stream."""
        if not new_host or new_host == self.host:
            return
        await self.streamer.stop()
        self._apply_new_host(new_host)

    def _get_saved_layout(self, mac_key: str) -> DeviceLayout | None:
        """Load persisted real DeviceLayout for this MAC from studio_data."""
        from . import get_saved_device_layout

        return get_saved_device_layout(self.hass, mac_key)

    async def _async_update_data(self) -> TwinklyDeviceSnapshot:
        """Fetch latest device state from the Twinkly controller (gracefully handles offline devices)."""
        if not self.host:
            resolved = await self._async_try_resolve_missing_host()
            if not resolved:
                return self._build_offline_snapshot()

        force_cat = self._force_catalog_refresh
        self._force_catalog_refresh = False

        try:
            snapshot = await self.client.fetch_full_snapshot(
                force_catalog_refresh=force_cat
            )
            mac_key = snapshot.gestalt.mac or self.coord_id
            if snapshot.layout.coordinates and not snapshot.layout.synthesized:
                from . import async_save_device_layout

                await async_save_device_layout(self.hass, mac_key, snapshot.layout)
            elif snapshot.layout.synthesized:
                saved = self._get_saved_layout(mac_key)
                if saved is not None:
                    snapshot.layout = saved
            snapshot.is_rt_streaming = self.streamer.is_streaming
            snapshot.active_rt_preset = self.streamer.active_preset
            self.last_error = None
            return snapshot
        except TwinklyError as err:
            self.last_error = str(err)
            # Keep last known operating state while clearly flagging offline (never overwrite mode to 'off')
            if self.data is not None:
                self.data.online = False
                self.data.is_rt_streaming = self.streamer.is_streaming
                self.data.active_rt_preset = self.streamer.active_preset
                return self.data
            return self._build_offline_snapshot()

    async def async_shutdown(self) -> None:
        """Clean up active UDP streams when unloading."""
        await self.streamer.stop()

    # -------------------------------------------------------------------------
    # High-level actions with serialization lock & strict Master routing
    # -------------------------------------------------------------------------

    async def async_set_mode(self, mode: str) -> None:
        """Set operating mode (routes to Master if device is Slave)."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            if mode != "rt" and target.streamer.is_streaming:
                await target.streamer.stop()
            await target.client.set_mode(mode)
        await target.async_request_refresh()
        if target is not self:
            await self.async_request_refresh()

    async def async_set_brightness(self, value_0_100: int) -> None:
        """Set brightness 0..100 (routes to Master if device is Slave)."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            await target.client.set_brightness(value_0_100, enabled=True)
        await target.async_request_refresh()

    async def async_set_color(
        self,
        red: int,
        green: int,
        blue: int,
        white: int | None = None,
    ) -> None:
        """Set static RGB/RGBW color (routes to Master if device is Slave)."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            if target.streamer.is_streaming:
                await target.streamer.stop()
            await target.client.set_color(
                red=red,
                green=green,
                blue=blue,
                white=white,
                switch_to_color_mode=True,
            )
        await target.async_request_refresh()

    async def async_select_movie(self, movie_id: int) -> None:
        """Activate a movie stored in flash memory."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            if target.streamer.is_streaming:
                await target.streamer.stop()
            await target.client.set_current_movie(movie_id, switch_mode=True)
        await target.async_request_refresh()

    async def async_select_playlist_item(self, item_id: int) -> None:
        """Activate a specific playlist entry by index."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            if target.streamer.is_streaming:
                await target.streamer.stop()
            await target.client.set_current_playlist_item(item_id)
        await target.async_request_refresh()

    async def async_step_playlist_or_movie(self, step: int = 1) -> None:
        """Advance to the next (+1) or previous (-1) playlist item or movie."""
        target = self.get_target_coordinator(strict=True)
        snap = target.data
        if not snap or not target.host:
            return

        if snap.mode == "playlist" and snap.playlist.entries:
            entries = snap.playlist.entries
            curr_idx = snap.playlist.current_id or 0
            next_idx = (curr_idx + step) % len(entries)
            await target.async_select_playlist_item(next_idx)
        elif snap.movies.movies:
            movies = snap.movies.movies
            ids = [m.id for m in movies]
            curr_id = snap.movies.current_movie_id
            curr_pos = ids.index(curr_id) if curr_id in ids else 0
            next_id = ids[(curr_pos + step) % len(ids)]
            await target.async_select_movie(next_id)

    async def async_select_music_driver(
        self, driver_id: int, unique_id: str = ""
    ) -> None:
        """Select a Twinkly Music driver and switch to music mode."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            if target.streamer.is_streaming:
                await target.streamer.stop()
            await target.client.set_music_driver(
                driver_id=driver_id,
                unique_id=unique_id or None,
                activate_music_mode=True,
            )
        await target.async_request_refresh()

    async def async_set_mic_sensitivity(self, sensitivity_0_100: int) -> None:
        """Set microphone sensitivity (0..100%) on Twinkly Music dongle."""
        clamped = max(0, min(100, int(sensitivity_0_100)))
        if self.data:
            self.data.music.sensitivity = clamped
        if self.host:
            async with self._cmd_lock:
                await self.client.set_music_sensitivity(clamped)
        self.async_update_listeners()

    async def async_set_music_driverset(self, driverset_id: int) -> None:
        """Select a music mood / driverset (e.g. Dance, Classic, Ambient)."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            if target.streamer.is_streaming:
                await target.streamer.stop()
            await target.client.set_music_driverset(
                driverset_id=int(driverset_id), activate_music_mode=True
            )
            target._force_catalog_refresh = True
        await target.async_request_refresh()

    async def async_set_music_auto_mode(self, enabled: bool = True) -> None:
        """Toggle random/automatic music preset cycling."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            if target.streamer.is_streaming:
                await target.streamer.stop()
            await target.client.set_music_auto_mode(enabled=enabled)
            target._force_catalog_refresh = True
        await target.async_request_refresh()

    async def async_next_music_driver(self) -> None:
        """Skip to the next music preset via hardware API."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            await target.client.next_music_driver()
            target._force_catalog_refresh = True
        await target.async_request_refresh()

    async def async_set_timer(self, time_on: int, time_off: int) -> None:
        """Configure the controller hardware on/off schedule timer."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with target._cmd_lock:
            await target.client.set_timer(time_on=int(time_on), time_off=int(time_off))
            target._force_catalog_refresh = True
        await target.async_request_refresh()

    async def async_rename_device(self, name: str) -> None:
        """Rename the device on the hardware controller and refresh state."""
        clean_name = str(name or "").strip()[:32]
        if not clean_name:
            raise ValueError("Device name cannot be empty")
        if not self.host:
            raise TwinklyError("Device is offline (no IP address)")
        async with self._cmd_lock:
            await self.client.set_device_name(clean_name)
        new_cfg = {**self.device_config, CONF_DEVICE_NAME: clean_name}
        self.device_config = new_cfg
        await self.async_request_refresh()

    async def async_delete_all_effects(self, include_group: bool = False) -> int:
        """Delete playlist and all stored movies from this device (or its entire sync group)."""
        target = self.get_target_coordinator(strict=True)
        targets: list[TwinklyProCoordinator] = [target]

        if include_group and target.data and target.data.sync.is_grouped:
            group_uid = target.data.sync.group_uid
            target_uuid = target.data.gestalt.uuid
            coordinators: dict[str, TwinklyProCoordinator] = (
                self.hass.data.get(DOMAIN, {}).get("coordinators", {})
            )
            seen_ids: set[int] = {id(target)}
            for other in coordinators.values():
                if id(other) in seen_ids or other.is_music_dongle or not other.host:
                    continue
                if not other.data or not other.data.online:
                    continue
                same_group = (
                    (bool(group_uid) and other.data.sync.group_uid == group_uid)
                    or (bool(target_uuid) and other.data.sync.master_uid == target_uuid)
                )
                if same_group:
                    seen_ids.add(id(other))
                    targets.append(other)

        cleared = 0
        for coord in targets:
            if not coord.host:
                continue
            async with coord._cmd_lock:
                if coord.streamer.is_streaming:
                    await coord.streamer.stop()
                try:
                    await coord.client.delete_playlist()
                except TwinklyError as err:
                    if not err.is_unsupported:
                        _LOGGER.debug(
                            "delete_playlist on %s returned: %s", coord.host, err
                        )
                await coord.client.delete_all_movies()
                coord._force_catalog_refresh = True
                cleared += 1

        await asyncio.gather(*(c.async_request_refresh() for c in targets))
        return cleared

    async def async_leave_sync_group(self) -> None:
        """Stop any active RT stream and remove this controller from its sync group."""
        if not self.host:
            return
        async with self._cmd_lock:
            if self.streamer.is_streaming:
                await self.streamer.stop()
            await self.client.set_sync(mode="none")
        await self.async_request_refresh()

    async def async_step_music_driver(self, step: int = 1) -> None:
        """Cycle to next (+1) or previous (-1) music preset on Twinkly Music dongle."""
        snap = self.data
        if not snap or not self.host:
            return
        drivers = snap.music.drivers
        if not drivers:
            async with self._cmd_lock:
                await self.client.set_music_enabled(True)
            await self.async_request_refresh()
            return
        ids = [d.id for d in drivers]
        curr_id = snap.music.current_driver_id
        curr_pos = ids.index(curr_id) if curr_id in ids else 0
        next_driver = drivers[(curr_pos + step) % len(drivers)]
        await self.async_select_music_driver(next_driver.id, next_driver.unique_id)

    async def async_start_rt_effect(
        self,
        preset: str = "rainbow_wave",
        fps: int = 25,
        params: dict[str, Any] | None = None,
    ) -> None:
        """Start live UDP Real-Time procedural streaming on this controller."""
        if preset not in BUILTIN_EFFECT_PRESETS:
            raise ValueError(f"Unknown effect preset '{preset}'")
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        prev_mode = (
            target.data.mode
            if target.data and target.data.mode and target.data.mode != "rt"
            else None
        )
        async with target._cmd_lock:
            await target.streamer.start_effect_stream(
                preset=preset,
                fps=fps,
                params=params,
                previous_mode=prev_mode,
            )
        await target.async_request_refresh()

    async def async_start_rt_raw_frames(
        self,
        raw_frames: bytes,
        frames_count: int,
        fps: int = 20,
        label: str = "cloud",
    ) -> None:
        """Start live UDP Real-Time streaming of precompiled raw LED frames."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")
        prev_mode = (
            target.data.mode
            if target.data and target.data.mode and target.data.mode != "rt"
            else None
        )
        async with target._cmd_lock:
            await target.streamer.start_raw_frames_stream(
                raw_frames=raw_frames,
                frames_count=frames_count,
                fps=fps,
                label=label,
                previous_mode=prev_mode,
            )
        await target.async_request_refresh()

    async def async_stop_rt_effect(self, restore_mode: str | None = None) -> None:
        """Stop live UDP Real-Time streaming and restore previous mode."""
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            return
        async with target._cmd_lock:
            await target.streamer.stop(restore_mode=restore_mode)
        await target.async_request_refresh()

    async def async_upload_generated_movie(
        self,
        name: str,
        preset: str = "rainbow_wave",
        duration_seconds: float = 6.0,
        fps: int = 20,
        params: dict[str, Any] | None = None,
        activate: bool = True,
        fit_mode: str = "stretch",
        effect_id: str | None = None,
    ) -> int:
        """Compile (or serve from disk cache) a 2D/3D procedural movie and upload to flash."""
        if preset not in BUILTIN_EFFECT_PRESETS:
            raise ValueError(f"Unknown effect preset '{preset}'")
        target = self.get_target_coordinator(strict=True)
        if not target.host:
            raise TwinklyError("Device is offline (no IP address)")

        clean_params = validate_effect_params(params)
        effective_fit = normalize_fit_mode(
            fit_mode or clean_params.get("fit_mode"), "stretch"
        )
        clean_params["fit_mode"] = effective_fit
        cache_eff_id = effect_id or f"preset_{preset}"
        movie_cache: TwinklyMovieCache | None = (
            self.hass.data.get(DOMAIN, {}).get("movie_cache")
        )

        async with target._cmd_lock:
            if target.streamer.is_streaming:
                await target.streamer.stop()

            gestalt = await target.client.get_gestalt()
            layout = await target.client.get_layout()
            layout_hash = compute_layout_hash(layout.coordinates)
            params_hash = TwinklyMovieCache.hash_params(clean_params)
            mac = gestalt.mac or target.coord_id

            cached = None
            cache_key = ""
            if movie_cache is not None:
                cache_key = TwinklyMovieCache.make_key(
                    mac=mac,
                    layout_hash=layout_hash,
                    effect_id=cache_eff_id,
                    fit_mode=effective_fit,
                    params_hash=params_hash,
                    fps=fps,
                    duration=duration_seconds,
                    bytes_per_led=gestalt.bytes_per_led,
                    color_profile=gestalt.led_profile,
                )
                cached = await self.hass.async_add_executor_job(
                    movie_cache.get, cache_key
                )

            if cached is not None:
                raw_bytes = cached.raw_bytes
                frames_count = cached.frames_number
                uid = cached.unique_id
            else:
                raw_bytes, frames_count, uid = await self.hass.async_add_executor_job(
                    compile_procedural_movie,
                    preset,
                    layout.coordinates,
                    duration_seconds,
                    fps,
                    gestalt.bytes_per_led,
                    clean_params,
                    gestalt.led_profile,
                    effective_fit,
                )
                if movie_cache is not None and cache_key:
                    await self.hass.async_add_executor_job(
                        movie_cache.put,
                        cache_key,
                        raw_bytes,
                        frames_count,
                        fps,
                        uid,
                        {
                            "mac": mac.lower(),
                            "layout_hash": layout_hash,
                            "effect_id": cache_eff_id,
                            "preset": preset,
                            "fit_mode": effective_fit,
                            "params_hash": params_hash,
                        },
                    )

            movie_id = await target.client.upload_movie(
                name=name,
                raw_frames=raw_bytes,
                frames_number=frames_count,
                fps=fps,
                leds_per_frame=gestalt.number_of_led,
                unique_id=uid,
                activate=activate,
            )
            target._force_catalog_refresh = True
        await target.async_request_refresh()
        return movie_id
