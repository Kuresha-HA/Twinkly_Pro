"""Unit tests for v0.9.0 stabilization, security, concurrency, and RGBW fixes."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.twinkly_pro.twinkly_client import (
    DeviceLayout,
    GestaltInfo,
    MAX_FRAMES,
    LedCoordinate,
    TwinklyClient,
    TwinklyCloudAuthError,
    TwinklyCloudClient,
    TwinklyError,
    TwinklyMovieCache,
    compile_2d_grid_movie,
    compile_custom_frames_movie,
    compile_procedural_movie,
    is_valid_device_host,
    resolve_safe_media_path,
)
from custom_components.twinkly_pro.twinkly_client.movie_encoder import (
    _hsv_to_rgb_bytes,
    _lerp_color,
    _rgb_bytes,
)


def _mock_response(
    status: int = 200,
    json_data=None,
    text_data: str = "",
    json_error: Exception | None = None,
) -> MagicMock:
    resp = MagicMock()
    resp.status = status
    if json_error is not None:
        resp.json = AsyncMock(side_effect=json_error)
    else:
        resp.json = AsyncMock(return_value=json_data)
    resp.text = AsyncMock(return_value=text_data)
    resp.read = AsyncMock(return_value=b"")
    resp.headers = {}
    resp.__aenter__ = AsyncMock(return_value=resp)
    resp.__aexit__ = AsyncMock(return_value=False)
    return resp


def test_rgbw_byte_order_is_wrgb() -> None:
    """Twinkly Gen II rgbw_raw firmware expects [W, R, G, B] wire order."""
    assert _rgb_bytes(10, 20, 30, bytes_per_led=4, w=40) == bytes((40, 10, 20, 30))
    assert _lerp_color((0, 0, 0), (100, 150, 200), 1.0, bytes_per_led=4) == bytes(
        (0, 100, 150, 200)
    )
    # Pure white HSV (s=0, v=1) puts non-zero white in byte 0 (W channel)
    hsv_white = _hsv_to_rgb_bytes(0.0, 0.0, 1.0, bytes_per_led=4)
    assert len(hsv_white) == 4
    assert hsv_white[0] > 0
    assert hsv_white[1:] == bytes((255, 255, 255))

    # Pure red HSV (h=0, s=1, v=1) -> W=0, R=255, G=0, B=0
    assert _hsv_to_rgb_bytes(0.0, 1.0, 1.0, bytes_per_led=4) == bytes((0, 255, 0, 0))

    # Custom frames movie emits [W, R, G, B]
    raw_custom, count = compile_custom_frames_movie(
        [[[11, 22, 33, 44]]], bytes_per_led=4, expected_led_count=1
    )
    assert count == 1
    assert raw_custom == bytes((44, 11, 22, 33))

    # 2D grid movie emits [W, R, G, B]
    coords = [LedCoordinate(x=0.0, y=0.0, z=0.0)]
    raw_grid, grid_frames, _ = compile_2d_grid_movie(
        [[[[5, 6, 7, 8]]]], coordinates=coords, bytes_per_led=4, color_profile="RGBW"
    )
    assert grid_frames == 1
    assert raw_grid == bytes((8, 5, 6, 7))

    # Procedural movie for RGBW emits 4 bytes per LED and uses key/meta v4
    raw_proc, proc_frames, _ = compile_procedural_movie(
        "waves", coords, duration_seconds=2.0, fps=10, bytes_per_led=4, color_profile="RGBW"
    )
    assert proc_frames >= 10
    assert len(raw_proc) == proc_frames * 4


def test_compile_2d_grid_movie_rejects_oversized_grid() -> None:
    """Guard against unbounded frames_grid dimensions causing memory exhaustion."""
    coords = [LedCoordinate(x=0.0, y=0.0, z=0.0)]
    tall_grid = [[(0, 0, 0)] for _ in range(65)]
    with pytest.raises(ValueError, match="Grid height"):
        compile_2d_grid_movie([tall_grid], coordinates=coords)

    wide_grid = [[(0, 0, 0)] * 65]
    with pytest.raises(ValueError, match="Grid width"):
        compile_2d_grid_movie([wide_grid], coordinates=coords)

    huge_frame = [[(0, 0, 0)] * 64 for _ in range(64)]
    with pytest.raises(ValueError, match="Total grid pixels"):
        compile_2d_grid_movie([huge_frame] * 121, coordinates=coords)

    with pytest.raises(ValueError, match="Too many frames"):
        compile_2d_grid_movie([[[(0, 0, 0)]]] * (MAX_FRAMES + 1), coordinates=coords)


def test_movie_cache_thread_safety_and_helpers(tmp_path: Path) -> None:
    """Concurrent threads hammering TwinklyMovieCache must not corrupt index.json."""
    cache = TwinklyMovieCache(tmp_path / "cache", max_bytes=10 * 1024 * 1024)

    def worker(worker_id: int) -> None:
        for i in range(15):
            eff_id = f"eff_{worker_id}_{i % 3}"
            key = cache.make_key(
                mac="aa:bb:cc:dd:ee:ff",
                layout_hash="lh1",
                effect_id=eff_id,
                fit_mode="cover",
                params_hash="p1",
                fps=20,
                duration=4.0,
                bytes_per_led=4,
                color_profile="RGBW",
            )
            payload = bytes([worker_id % 255, i % 255]) * 16
            cache.put(
                key=key,
                raw_bytes=payload,
                frames_number=4,
                fps=20,
                unique_id=f"uid-{worker_id}-{i}",
                metadata={
                    "mac": "aa:bb:cc:dd:ee:ff",
                    "layout_hash": "lh1",
                    "effect_id": eff_id,
                    "fit_mode": "cover",
                },
            )
            got = cache.get(key)
            assert got is not None
            assert got.raw_bytes == payload
            _ = cache.stats()
            _ = cache.list_cached_effect_keys("aa:bb:cc:dd:ee:ff", "lh1")

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(worker, wid) for wid in range(6)]
        for f in futs:
            f.result()

    # Index JSON must be valid and find_by_effect / delete_effect must work
    raw_idx = json.loads((tmp_path / "cache" / "index.json").read_text(encoding="utf-8"))
    assert isinstance(raw_idx, dict)
    assert len(raw_idx) == 18

    matched = cache.find_by_effect("AA:BB:CC:DD:EE:FF", "lh1", "eff_2_1", "cover")
    assert matched is not None
    assert matched.metadata["effect_id"] == "eff_2_1"

    removed = cache.delete_effect("eff_2_1")
    assert removed == 1
    assert cache.find_by_effect("aa:bb:cc:dd:ee:ff", "lh1", "eff_2_1", "cover") is None
    assert cache.stats()["entries"] == 17


@pytest.mark.asyncio
async def test_client_fw_version_does_not_cache_unknown_on_error() -> None:
    """Transient errors fetching fw/version must not permanently cache 'unknown'."""
    client = TwinklyClient("192.168.1.50")
    client._request = AsyncMock(  # type: ignore[method-assign]
        side_effect=[TwinklyError("timeout"), {"version": "2.8.18"}]
    )
    assert await client.get_firmware_version() == "unknown"
    assert await client.get_firmware_version() == "2.8.18"
    # Now cached
    assert await client.get_firmware_version() == "2.8.18"
    assert client._request.await_count == 2


@pytest.mark.asyncio
async def test_client_invalid_non_empty_json_raises() -> None:
    """Empty 200 body stays OK, while non-empty non-JSON raises TwinklyError."""
    session = MagicMock()
    session.closed = False
    session.request = MagicMock(
        side_effect=[
            _mock_response(200, text_data="", json_error=ValueError("no json")),
            _mock_response(200, text_data="<html>proxy error</html>", json_error=ValueError("bad json")),
        ]
    )
    client = TwinklyClient("192.168.1.51", session=session)
    assert await client._request("GET", "gestalt", authenticated=False) == {"code": 1000}
    with pytest.raises(TwinklyError, match="Invalid JSON response"):
        await client._request("GET", "gestalt", authenticated=False)


@pytest.mark.asyncio
async def test_client_upload_movie_missing_id_falls_back_to_movie_mode() -> None:
    """If movies/new omits 'id', upload_movie switches to movie mode instead of selecting ID 0."""
    session = MagicMock()
    session.closed = False
    client = TwinklyClient("192.168.1.52", session=session)
    client._auth_token = "tok"
    client.authenticate = AsyncMock(return_value="tok")  # type: ignore[method-assign]
    client._request = AsyncMock(return_value={"code": 1000})  # type: ignore[method-assign]
    client.set_current_movie = AsyncMock()  # type: ignore[method-assign]
    client.set_mode = AsyncMock()  # type: ignore[method-assign]
    client._probed_features["supports_multi_movies"] = True

    movie_id = await client.upload_movie(
        name="Test",
        raw_frames=b"\x01\x02\x03" * 4,
        frames_number=2,
        fps=10,
        leds_per_frame=2,
        unique_id="uid-123",
        activate=True,
    )
    assert movie_id == 0
    client.set_current_movie.assert_not_awaited()
    client.set_mode.assert_awaited_once_with("movie")


@pytest.mark.asyncio
async def test_cloud_401_marks_token_expired() -> None:
    """When every probed Twinkly Cloud endpoint returns 401/403, token_expired=True."""
    session = MagicMock()
    session.closed = False
    session.get = MagicMock(side_effect=lambda *args, **kwargs: _mock_response(401, text_data="Unauthorized"))
    cloud = TwinklyCloudClient(session=session)
    cloud.set_token("expired-token")
    res = await cloud.fetch_cloud_effects_catalog(verbose_log=False)
    assert res["authenticated"] is False
    assert res["token_expired"] is True


@pytest.mark.asyncio
async def test_cloud_compile_401_raises_auth_error() -> None:
    """HTTP 401 from /v3/effects/build/inline raises TwinklyCloudAuthError."""
    session = MagicMock()
    session.closed = False
    session.post = MagicMock(return_value=_mock_response(401, text_data="Unauthorized"))
    cloud = TwinklyCloudClient(session=session)
    cloud.set_token("expired-token")
    with pytest.raises(TwinklyCloudAuthError):
        await cloud.compile_cloud_effect(
            source_uuid="00000000-0000-4000-8000-000000000001",
            coordinates=[LedCoordinate(x=0.0, y=0.0, z=0.0)],
        )


def test_config_flow_host_validation() -> None:
    """Reject URL/SSRF injection payloads in manual host input."""
    assert is_valid_device_host("192.168.1.42") is True
    assert is_valid_device_host("fe80::1") is True
    assert is_valid_device_host("twinkly-tree.local") is True
    assert is_valid_device_host("kitchen-lights") is True

    assert is_valid_device_host("") is False
    assert is_valid_device_host("127.0.0.1:8123#") is False
    assert is_valid_device_host("user@192.168.1.42") is False
    assert is_valid_device_host("http://192.168.1.42") is False
    assert is_valid_device_host("192.168.1.42/xled") is False
    assert is_valid_device_host("192.168.1.42?foo=bar") is False
    assert is_valid_device_host("192.168.1.42 ") is True  # stripped safely
    assert is_valid_device_host("bad host") is False


def test_safe_media_path_blocks_traversal(tmp_path: Path) -> None:
    """Media view resolver must keep all reads strictly inside media_root."""
    root = tmp_path / "media"
    sub = root / "cloud_previews_v2"
    sub.mkdir(parents=True)
    good = sub / "abc123.gif"
    good.write_bytes(b"GIF89a")
    secret = tmp_path / "secrets.yaml"
    secret.write_text("password: nope", encoding="utf-8")

    assert resolve_safe_media_path(root, "cloud_previews_v2/abc123.gif") == good.resolve()
    assert resolve_safe_media_path(root, "../secrets.yaml") is None
    assert resolve_safe_media_path(root, "cloud_previews_v2/../../secrets.yaml") is None
    assert resolve_safe_media_path(root, "/etc/passwd") is None
    assert resolve_safe_media_path(root, "cloud_previews_v2\\abc123.gif") is None
    assert resolve_safe_media_path(root, "abc\x00.gif") is None
    assert resolve_safe_media_path(root, "missing.gif") is None


def test_product_aware_default_layouts() -> None:
    """Fallback shapes must match Twinkly product types instead of always drawing a tree."""
    curtain_coords, curtain_src = DeviceLayout.create_default_coordinates(
        400, product_code="TWC400STP", device_name="Curtain-400"
    )
    assert curtain_src == "2d"
    assert len(curtain_coords) == 400
    assert all(c.z == 0.0 for c in curtain_coords)

    icicle_coords, icicle_src = DeviceLayout.create_default_coordinates(
        190, product_code="TWI190STP", device_name="Icicle"
    )
    assert icicle_src == "2d"
    assert len(icicle_coords) == 190
    assert all(c.z == 0.0 for c in icicle_coords)

    sq_coords, sq_src = DeviceLayout.create_default_coordinates(
        64, product_code="TWSQ064", device_name="Squares"
    )
    assert sq_src == "2d"
    assert len(sq_coords) == 64
    assert all(c.z == 0.0 for c in sq_coords)

    tree_coords, tree_src = DeviceLayout.create_default_coordinates(
        400, product_code="TWS400STP", device_name="Tree"
    )
    assert tree_src == "3d"
    assert len(tree_coords) == 400
    assert any(abs(c.z) > 0.1 for c in tree_coords)


def test_device_layout_storage_roundtrip() -> None:
    """Compact to_storage_dict() round-trips through DeviceLayout.from_dict() cleanly."""
    original = DeviceLayout(
        source="2d",
        synthesized=False,
        uuid="layout-uuid-1",
        aspect_xy=1,
        aspect_xz=0,
        coordinates=[
            LedCoordinate(x=-0.5, y=1.0, z=0.0),
            LedCoordinate(x=0.5, y=0.0, z=0.25),
        ],
    )
    stored = original.to_storage_dict()
    assert stored["coordinates"] == [[-0.5, 1.0, 0.0], [0.5, 0.0, 0.25]]
    restored = DeviceLayout.from_dict(stored, fallback_led_count=0)
    assert restored.source == "2d"
    assert restored.synthesized is False
    assert restored.uuid == "layout-uuid-1"
    assert len(restored.coordinates) == 2
    assert restored.coordinates[1].z == pytest.approx(0.25)


@pytest.mark.asyncio
async def test_client_get_layout_retries_after_transient_error() -> None:
    """A transient /led/layout/full failure must not permanently cache a synthesized layout."""
    session = MagicMock()
    session.closed = False
    client = TwinklyClient("192.168.1.55", session=session)
    client._cached_gestalt = GestaltInfo(
        product_name="Twinkly Curtain",
        product_code="TWC210STP",
        device_name="Curtain",
        mac="aa:bb:cc:00:11:22",
        number_of_led=210,
    )
    real_payload = {
        "source": "2d",
        "synthesized": False,
        "uuid": "real-curtain",
        "coordinates": [{"x": -0.2, "y": 0.9, "z": 0.0}, {"x": 0.2, "y": 0.1, "z": 0.0}],
    }
    client._request = AsyncMock(  # type: ignore[method-assign]
        side_effect=[TwinklyError("timeout"), real_payload]
    )

    first = await client.get_layout()
    assert first.synthesized is True
    assert first.source == "2d"
    assert len(first.coordinates) == 210
    assert all(c.z == 0.0 for c in first.coordinates)
    assert client._cached_layout is None

    second = await client.get_layout()
    assert second.synthesized is False
    assert second.uuid == "real-curtain"
    assert len(second.coordinates) == 2
    assert client._cached_layout is second

    third = await client.get_layout()
    assert third is second
    assert client._request.await_count == 2


def test_builtin_and_known_presets_parity() -> None:
    """All 80 BUILTIN_EFFECT_PRESETS and 16 MUSIC_PRESET_KEYS must exist in KNOWN_PRESETS."""
    from custom_components.twinkly_pro.const import (
        BUILTIN_EFFECT_PRESETS,
        MUSIC_PRESET_KEYS,
    )
    from custom_components.twinkly_pro.twinkly_client import KNOWN_PRESETS

    assert len(KNOWN_PRESETS) == 80
    assert len(BUILTIN_EFFECT_PRESETS) == 80
    assert set(BUILTIN_EFFECT_PRESETS.keys()) == KNOWN_PRESETS
    assert len(MUSIC_PRESET_KEYS) == 16
    assert set(MUSIC_PRESET_KEYS).issubset(KNOWN_PRESETS)


def test_vol3d_shaders_depend_on_z_axis() -> None:
    """Every true 3D volumetric shader must produce distinct colors for front vs back Z."""
    from custom_components.twinkly_pro.twinkly_client import (
        KNOWN_PRESETS,
        generate_effect_frame,
    )

    vol3d_keys = sorted(k for k in KNOWN_PRESETS if k.startswith("vol3d_"))
    assert len(vol3d_keys) == 8

    for preset in vol3d_keys:
        diff_found = False
        for phase in (0.05, 0.22, 0.41, 0.63, 0.81):
            f_front = generate_effect_frame(
                preset=preset,
                normalized_coords=[(0.72, 0.52, 0.12, True)],
                phase=phase,
                bytes_per_led=3,
            )
            f_back = generate_effect_frame(
                preset=preset,
                normalized_coords=[(0.72, 0.52, 0.55, True)],
                phase=phase,
                bytes_per_led=3,
            )
            if f_front != f_back:
                diff_found = True
                break
        assert diff_found, f"3D shader '{preset}' did not vary along the Z axis"


def test_ext_rank_prefers_hd_video_and_inspect_gif_dimensions() -> None:
    """HD video (.mp4/.webm) must outrank .gif and static images; GIF header dimensions parsed accurately."""
    import struct
    from custom_components.twinkly_pro import _EXT_RANK, _inspect_gif_dimensions

    assert _EXT_RANK[".mp4"] > _EXT_RANK[".webp"] > _EXT_RANK[".gif"] > _EXT_RANK[".jpg"]
    assert _EXT_RANK[".webm"] == _EXT_RANK[".mp4"]
    fake_gif = b"GIF89a" + struct.pack("<HH", 128, 96) + b"\x91\x00\x00"
    assert _inspect_gif_dimensions(fake_gif) == "128x96"
    assert _inspect_gif_dimensions(b"\x89PNG\r\n\x1a\n") == ""

