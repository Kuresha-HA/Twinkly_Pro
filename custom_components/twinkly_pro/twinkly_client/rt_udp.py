"""Real-time UDP frame streaming engine for Twinkly (Port 7777, v3 protocol)."""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from typing import Any

from .client import TwinklyClient, TwinklyError
from .models import DeviceCapabilities
from .movie_encoder import (
    MAX_FPS,
    MIN_FPS,
    generate_effect_frame,
    map_coordinates,
    validate_effect_params,
)

_LOGGER = logging.getLogger(__name__)

UDP_RT_PORT = 7777
MAX_FRAGMENT_PAYLOAD = 900  # 300 RGB LEDs or 225 RGBW LEDs per UDP packet
MAX_V3_FRAGMENTS = 255
MAX_CONSECUTIVE_SEND_ERRORS = 10

RT_STATE_STOPPED = "stopped"
RT_STATE_STARTING = "starting"
RT_STATE_RUNNING = "running"
RT_STATE_STOPPING = "stopping"
RT_STATE_FAILED = "failed"


class TwinklyRealtimeStreamer:
    """Manages UDP real-time frame transmission and background procedural streaming."""

    def __init__(self, client: TwinklyClient, port: int = UDP_RT_PORT) -> None:
        """Initialize the UDP streamer for a TwinklyClient."""
        self.client = client
        self.port = port
        self._sock: socket.socket | None = None
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._running = False
        self.state: str = RT_STATE_STOPPED
        self.last_error: str | None = None
        self.active_preset: str = ""
        self.active_params: dict[str, Any] = {}
        self._previous_mode: str | None = None
        self._consecutive_send_errors: int = 0

    @property
    def is_streaming(self) -> bool:
        """Return True if a background RT effect loop is currently active."""
        return (
            self.state == RT_STATE_RUNNING
            and self._running
            and self._task is not None
            and not self._task.done()
        )

    def _ensure_socket(self) -> socket.socket:
        """Create non-blocking UDP socket if not already open."""
        if self._sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setblocking(False)
            self._sock = sock
        return self._sock

    def _close_socket(self) -> None:
        """Close the UDP socket safely (idempotent)."""
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def close_sync(self) -> None:
        """Synchronously abort task and close UDP socket (used when host IP changes)."""
        self._running = False
        self.active_preset = ""
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
        self._close_socket()
        self.state = RT_STATE_STOPPED

    @staticmethod
    def build_v1_packets(
        raw_token: bytes, frame_bytes: bytes, bytes_per_led: int = 3
    ) -> list[bytes]:
        """Build Twinkly Gen I (v1) UDP packet from a raw frame buffer.

        Packet header structure (10 bytes):
        - Byte 0: 0x01 (protocol version 1)
        - Bytes 1..8: 8-byte decoded authentication token
        - Byte 9: LED count (capped at 255)
        """
        token_8 = (raw_token or b"\x00" * 8)[:8].ljust(8, b"\x00")
        led_count = min(255, max(0, len(frame_bytes) // max(1, bytes_per_led)))
        header = b"\x01" + token_8 + bytes((led_count,))
        return [header + frame_bytes]

    @staticmethod
    def build_v3_packets(raw_token: bytes, frame_bytes: bytes) -> list[bytes]:
        """Build Twinkly v3 UDP packets from a raw frame buffer.

        Packet header structure (12 bytes):
        - Byte 0: 0x03 (protocol version 3)
        - Bytes 1..8: 8-byte decoded authentication token
        - Bytes 9..10: 0x00, 0x00
        - Byte 11: fragment index (0..255)
        - Bytes 12..N: LED byte slice (up to 900 bytes per packet)
        """
        token_8 = (raw_token or b"\x00" * 8)[:8].ljust(8, b"\x00")
        packets: list[bytes] = []
        total_len = len(frame_bytes)
        fragment_idx = 0

        for offset in range(0, max(1, total_len), MAX_FRAGMENT_PAYLOAD):
            if fragment_idx > MAX_V3_FRAGMENTS:
                raise ValueError(
                    f"Frame too large ({total_len} bytes): exceeds {MAX_V3_FRAGMENTS + 1} UDP v3 fragments"
                )
            chunk = frame_bytes[offset : offset + MAX_FRAGMENT_PAYLOAD]
            header = b"\x03" + token_8 + b"\x00\x00" + bytes((fragment_idx,))
            packets.append(header + chunk)
            fragment_idx += 1

        return packets

    async def send_frame(
        self,
        frame_bytes: bytes,
        rt_version: int = 3,
        bytes_per_led: int = 3,
    ) -> bool:
        """Send a single raw RGB/RGBW/AWW frame over UDP. Returns True if all packets sent."""
        if not self.client.raw_token:
            await self.client.authenticate()

        raw_token = self.client.raw_token or b"\x00" * 8
        if rt_version == 1:
            packets = self.build_v1_packets(
                raw_token, frame_bytes, bytes_per_led=bytes_per_led
            )
        else:
            packets = self.build_v3_packets(raw_token, frame_bytes)
        sock = self._ensure_socket()
        target = (self.client.host, self.port)

        all_ok = True
        for pkt in packets:
            try:
                sock.sendto(pkt, target)
            except OSError as err:
                all_ok = False
                self._consecutive_send_errors += 1
                self.last_error = f"UDP sendto failed: {err}"
                _LOGGER.debug("UDP sendto error on %s: %s", self.client.host, err)
                break
        if all_ok:
            self._consecutive_send_errors = 0
        return all_ok

    async def start_effect_stream(
        self,
        preset: str = "rainbow_wave",
        fps: int = 25,
        params: dict[str, Any] | None = None,
        previous_mode: str | None = None,
    ) -> None:
        """Switch device to RT mode and start continuous UDP procedural streaming."""
        async with self._lock:
            await self._stop_locked(restore_mode=None)

            self.state = RT_STATE_STARTING
            self.last_error = None
            self._consecutive_send_errors = 0

            try:
                if not self.client.raw_token:
                    await self.client.authenticate()

                if previous_mode is not None:
                    self._previous_mode = previous_mode
                else:
                    try:
                        curr = await self.client.get_mode()
                        if curr and curr != "rt":
                            self._previous_mode = curr
                    except TwinklyError:
                        self._previous_mode = self._previous_mode or "off"

                clean_fps = max(MIN_FPS, min(MAX_FPS, int(fps)))
                clean_params = validate_effect_params(params)

                await self.client.set_mode("rt")
                gestalt = await self.client.get_gestalt()
                caps = DeviceCapabilities.from_gestalt(gestalt)
                layout = await self.client.get_layout()
                norm_coords = map_coordinates(
                    layout.coordinates,
                    fit_mode=str(clean_params.get("fit_mode", "stretch")),
                )

                self.active_preset = preset
                self.active_params = clean_params
                self._running = True
                self.state = RT_STATE_RUNNING
                self._task = asyncio.create_task(
                    self._stream_loop(
                        preset=preset,
                        norm_coords=norm_coords,
                        bytes_per_led=gestalt.bytes_per_led,
                        fps=clean_fps,
                        params=self.active_params,
                        rt_version=caps.rt_protocol_version,
                        color_profile=caps.color_profile,
                    )
                )
            except Exception as err:
                self._running = False
                self.active_preset = ""
                self.state = RT_STATE_FAILED
                self.last_error = str(err)
                self._close_socket()
                raise

    async def start_raw_frames_stream(
        self,
        raw_frames: bytes,
        frames_count: int,
        fps: int = 20,
        label: str = "cloud",
        previous_mode: str | None = None,
    ) -> None:
        """Switch device to RT mode and stream precompiled raw LED frames over UDP."""
        if not raw_frames or frames_count < 1:
            raise ValueError("raw_frames and frames_count >= 1 are required")
        frame_size = len(raw_frames) // int(frames_count)
        if frame_size < 1 or frame_size * int(frames_count) != len(raw_frames):
            raise ValueError(
                f"raw_frames length ({len(raw_frames)}) must be evenly divisible by frames_count ({frames_count})"
            )

        async with self._lock:
            await self._stop_locked(restore_mode=None)

            self.state = RT_STATE_STARTING
            self.last_error = None
            self._consecutive_send_errors = 0

            try:
                if not self.client.raw_token:
                    await self.client.authenticate()

                if previous_mode is not None:
                    self._previous_mode = previous_mode
                else:
                    try:
                        curr = await self.client.get_mode()
                        if curr and curr != "rt":
                            self._previous_mode = curr
                    except TwinklyError:
                        self._previous_mode = self._previous_mode or "off"

                clean_fps = max(MIN_FPS, min(MAX_FPS, int(fps)))
                await self.client.set_mode("rt")
                gestalt = await self.client.get_gestalt()
                caps = DeviceCapabilities.from_gestalt(gestalt)

                self.active_preset = str(label or "cloud")[:32]
                self.active_params = {"source": "raw_frames"}
                self._running = True
                self.state = RT_STATE_RUNNING
                self._task = asyncio.create_task(
                    self._raw_stream_loop(
                        raw_frames=raw_frames,
                        frames_count=int(frames_count),
                        frame_size=frame_size,
                        bytes_per_led=gestalt.bytes_per_led,
                        fps=clean_fps,
                        rt_version=caps.rt_protocol_version,
                    )
                )
            except Exception as err:
                self._running = False
                self.active_preset = ""
                self.state = RT_STATE_FAILED
                self.last_error = str(err)
                self._close_socket()
                raise

    async def _raw_stream_loop(
        self,
        raw_frames: bytes,
        frames_count: int,
        frame_size: int,
        bytes_per_led: int,
        fps: int,
        rt_version: int = 3,
    ) -> None:
        """Background loop looping precompiled raw frame slices over UDP."""
        frame_interval = 1.0 / float(fps)
        start_time = time.monotonic()
        last_mode_keepalive = start_time
        unexpected_failure = False
        idx = 0

        try:
            while self._running:
                now = time.monotonic()
                if now - last_mode_keepalive > 45.0:
                    last_mode_keepalive = now
                    try:
                        await self.client.set_mode("rt")
                    except TwinklyError as err:
                        _LOGGER.debug(
                            "RT raw keepalive set_mode failed on %s: %s",
                            self.client.host,
                            err,
                        )

                start = idx * frame_size
                frame = raw_frames[start : start + frame_size]
                idx = (idx + 1) % frames_count

                await self.send_frame(
                    frame,
                    rt_version=rt_version,
                    bytes_per_led=bytes_per_led,
                )
                if self._consecutive_send_errors >= MAX_CONSECUTIVE_SEND_ERRORS:
                    unexpected_failure = True
                    self.state = RT_STATE_FAILED
                    self.last_error = (
                        f"Stopped RT stream after {self._consecutive_send_errors} consecutive UDP errors"
                    )
                    _LOGGER.warning("%s on %s", self.last_error, self.client.host)
                    break

                work_duration = time.monotonic() - now
                await asyncio.sleep(max(0.005, frame_interval - work_duration))
        except asyncio.CancelledError:
            pass
        except Exception as err:
            unexpected_failure = True
            self.state = RT_STATE_FAILED
            self.last_error = str(err)
            _LOGGER.warning("RT raw stream loop error on %s: %s", self.client.host, err)
        finally:
            self._running = False
            self._close_socket()
            if unexpected_failure:
                self.active_preset = ""
                fallback_mode = (
                    self._previous_mode
                    if self._previous_mode and self._previous_mode != "rt"
                    else "off"
                )
                try:
                    await self.client.set_mode(fallback_mode)
                except TwinklyError:
                    pass

    async def _stream_loop(
        self,
        preset: str,
        norm_coords: list[tuple[float, float, float, bool]],
        bytes_per_led: int,
        fps: int,
        params: dict[str, Any],
        rt_version: int = 3,
        color_profile: str = "RGB",
    ) -> None:
        """Background loop sending UDP frames at the target frame rate."""
        frame_interval = 1.0 / float(fps)
        start_time = time.monotonic()
        last_mode_keepalive = start_time
        unexpected_failure = False

        try:
            while self._running:
                now = time.monotonic()
                elapsed = now - start_time
                # One cycle every 5 seconds at speed=1.0
                phase = elapsed / 5.0

                # Periodically refresh token/RT mode every 45 seconds so device stays in RT
                if now - last_mode_keepalive > 45.0:
                    last_mode_keepalive = now
                    try:
                        await self.client.set_mode("rt")
                    except TwinklyError as err:
                        _LOGGER.debug(
                            "RT keepalive set_mode failed on %s: %s",
                            self.client.host,
                            err,
                        )

                frame = generate_effect_frame(
                    preset=preset,
                    normalized_coords=norm_coords,
                    phase=phase,
                    bytes_per_led=bytes_per_led,
                    params=params,
                    color_profile=color_profile,
                )
                await self.send_frame(
                    frame,
                    rt_version=rt_version,
                    bytes_per_led=bytes_per_led,
                )
                if self._consecutive_send_errors >= MAX_CONSECUTIVE_SEND_ERRORS:
                    unexpected_failure = True
                    self.state = RT_STATE_FAILED
                    self.last_error = (
                        f"Stopped RT stream after {self._consecutive_send_errors} consecutive UDP errors"
                    )
                    _LOGGER.warning("%s on %s", self.last_error, self.client.host)
                    break

                work_duration = time.monotonic() - now
                await asyncio.sleep(max(0.005, frame_interval - work_duration))
        except asyncio.CancelledError:
            pass
        except Exception as err:
            unexpected_failure = True
            self.state = RT_STATE_FAILED
            self.last_error = str(err)
            _LOGGER.warning("RT stream loop error on %s: %s", self.client.host, err)
        finally:
            self._running = False
            self._close_socket()
            if unexpected_failure:
                self.active_preset = ""
                fallback_mode = (
                    self._previous_mode
                    if self._previous_mode and self._previous_mode != "rt"
                    else "off"
                )
                try:
                    await self.client.set_mode(fallback_mode)
                except TwinklyError:
                    pass

    async def _stop_locked(self, restore_mode: str | None = None) -> None:
        """Internal stop implementation (must be called under self._lock)."""
        if self.state != RT_STATE_FAILED:
            self.state = RT_STATE_STOPPING
        self._running = False
        self.active_preset = ""

        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        self._close_socket()

        target_restore = restore_mode
        if target_restore is None and self._previous_mode and self._previous_mode != "rt":
            target_restore = self._previous_mode

        if target_restore:
            try:
                await self.client.set_mode(target_restore)
            except TwinklyError:
                pass

        if self.state != RT_STATE_FAILED:
            self.state = RT_STATE_STOPPED

    async def stop(self, restore_mode: str | None = None) -> None:
        """Stop the background UDP streaming loop and optionally restore operating mode."""
        async with self._lock:
            await self._stop_locked(restore_mode=restore_mode)
