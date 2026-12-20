"""Unit tests for the Twinkly Pro XLED client, models, movie encoder, and UDP RT packer."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from aiohttp import web
import pytest

from custom_components.twinkly_pro.twinkly_client import (
    CURATED_GALLERY_TEMPLATES,
    DeviceCapabilities,
    DeviceLayout,
    DiscoveredTwinklyDevice,
    GestaltInfo,
    LedCoordinate,
    MoviesState,
    PlaylistState,
    SyncInfo,
    TwinklyAuthError,
    TwinklyClient,
    TwinklyCloudClient,
    TwinklyConnectionError,
    TwinklyError,
    TwinklyRealtimeStreamer,
    compile_custom_frames_movie,
    compile_procedural_movie,
    validate_effect_params,
)
from custom_components.twinkly_pro.twinkly_client.discovery import (
    _TwinklyDiscoveryProtocol,
)


def test_gestalt_parsing() -> None:
    """Verify GestaltInfo parses device hardware profile accurately."""
    raw = {
        "product_name": "Twinkly",
        "hardware_version": "100",
        "bytes_per_led": 3,
        "hw_id": "001122",
        "product_code": "TWS250STP-B",
        "device_name": "Christmas Tree",
        "mac": "AA:BB:CC:DD:EE:FF",
        "uuid": "12345678-1234-5678-1234-567812345678",
        "number_of_led": 250,
        "led_profile": "RGB",
        "frame_rate": 25.0,
        "movie_capacity": 1200,
    }
    info = GestaltInfo.from_dict(raw)
    assert info.device_name == "Christmas Tree"
    assert info.mac == "aa:bb:cc:dd:ee:ff"
    assert info.number_of_led == 250
    assert info.led_profile == "RGB"
    assert info.bytes_per_led == 3


def test_sync_parsing() -> None:
    """Verify SyncInfo detects master and slave roles properly."""
    master_sync = SyncInfo.from_dict(
        {"sync": {"mode": "master", "group_uid": "grp_123"}}
    )
    assert master_sync.is_grouped is True
    assert master_sync.is_master is True
    assert master_sync.is_slave is False
    assert master_sync.group_uid == "grp_123"

    slave_sync = SyncInfo.from_dict(
        {
            "sync": {
                "mode": "slave",
                "group_uid": "grp_123",
                "master_uid": "uuid_master",
                "slave_id": 1,
            }
        }
    )
    assert slave_sync.is_grouped is True
    assert slave_sync.is_master is False
    assert slave_sync.is_slave is True


def test_movies_and_playlist_linking() -> None:
    """Verify MoviesState and PlaylistState link movie names via unique_id."""
    movies_raw = {
        "movies": [
            {
                "id": 0,
                "name": "Aurora Glow",
                "unique_id": "uid-aurora-1",
                "descriptor_type": "rgb_raw",
                "leds_per_frame": 250,
                "frames_number": 100,
                "fps": 20,
            },
            {
                "id": 1,
                "name": "Cyber Wave",
                "unique_id": "uid-cyber-2",
                "descriptor_type": "rgb_raw",
                "leds_per_frame": 250,
                "frames_number": 120,
                "fps": 25,
            },
        ],
        "available_frames": 980,
        "max_capacity": 1200,
        "max": 15,
    }
    movies_state = MoviesState.from_dict(
        movies_raw, {"id": 1, "unique_id": "uid-cyber-2"}
    )
    assert len(movies_state.movies) == 2
    assert movies_state.current_movie_id == 1

    playlist_raw = {
        "entries": [
            {"unique_id": "uid-aurora-1", "duration": 45},
            {"unique_id": "uid-cyber-2", "duration": 60},
        ]
    }
    playlist_state = PlaylistState.from_dict(
        playlist_raw,
        {"id": 0, "unique_id": "uid-aurora-1"},
        movies=movies_state.movies,
    )
    assert len(playlist_state.entries) == 2
    assert playlist_state.entries[0].name == "Aurora Glow"
    assert playlist_state.entries[0].movie_id == 0
    assert playlist_state.entries[1].name == "Cyber Wave"
    assert playlist_state.entries[1].duration == 60


@pytest.mark.parametrize(
    "preset",
    [
        "rainbow_wave",
        "gradient_flow",
        "plasma_2d",
        "sparkle_twinkle",
        "fire_flame",
        "equalizer_bars",
        "matrix_rain",
        "aurora_borealis",
    ],
)
def test_all_procedural_presets_compile(preset: str) -> None:
    """Verify every built-in procedural 2D/3D preset compiles valid frame buffers."""
    coords = DeviceLayout.create_default_tree_coordinates(40)
    raw_bytes, frames_count, uid = compile_procedural_movie(
        preset=preset,
        coordinates=coords,
        duration_seconds=1.0,
        fps=10,
        bytes_per_led=3,
    )
    assert frames_count == 10
    assert len(raw_bytes) == 10 * 40 * 3
    assert len(uid) == 36


def test_custom_frames_compiler() -> None:
    """Verify custom RGB frames compiler outputs expected binary payload."""
    frames = [
        [[255, 0, 128], [0, 255, 64]],
        [[10, 20, 30], [40, 50, 60]],
    ]
    buf, count = compile_custom_frames_movie(frames, bytes_per_led=3)
    assert count == 2
    assert buf == bytes([255, 0, 128, 0, 255, 64, 10, 20, 30, 40, 50, 60])


def test_udp_v3_packet_fragmentation() -> None:
    """Verify UDP v3 packet builder fragments frames larger than 300 RGB LEDs."""
    token = base64.b64decode("AAECAwQFBgc=")  # 8 bytes
    # 400 RGB LEDs = 1200 bytes -> should split into 2 fragments (900 + 300)
    frame = bytes([i % 256 for i in range(1200)])
    packets = TwinklyRealtimeStreamer.build_v3_packets(token, frame)
    assert len(packets) == 2
    assert packets[0][0] == 3
    assert packets[0][1:9] == token
    assert packets[0][11] == 0
    assert len(packets[0]) == 12 + 900

    assert packets[1][0] == 3
    assert packets[1][11] == 1
    assert len(packets[1]) == 12 + 300


def test_curated_gallery_templates() -> None:
    """Ensure curated gallery templates have valid presets and color parameters."""
    assert len(CURATED_GALLERY_TEMPLATES) >= 8
    for tpl in CURATED_GALLERY_TEMPLATES:
        assert "id" in tpl
        assert "name" in tpl
        assert "preset" in tpl
        assert "params" in tpl


@pytest.mark.asyncio
async def test_client_auth_and_movie_upload_over_http() -> None:
    """Verify TwinklyClient challenge-response auth and movie upload against a live HTTP test server."""
    received_uploads: list[bytes] = []
    state: dict[str, Any] = {"mode": "off"}

    async def handle_gestalt(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "device_name": "Living Room Tree",
                "mac": "11:22:33:44:55:66",
                "uuid": "uuid-tree-1",
                "number_of_led": 10,
                "led_profile": "RGB",
                "bytes_per_led": 3,
                "code": 1000,
            }
        )

    async def handle_login(request: web.Request) -> web.Response:
        body = await request.json()
        assert "challenge" in body
        return web.json_response(
            {
                "authentication_token": "AAECAwQFBgc=",
                "challenge-response": "resp123",
                "code": 1000,
            }
        )

    async def handle_verify(request: web.Request) -> web.Response:
        assert request.headers.get("X-Auth-Token") == "AAECAwQFBgc="
        return web.json_response({"code": 1000})

    async def handle_movies_new(request: web.Request) -> web.Response:
        assert request.headers.get("X-Auth-Token") == "AAECAwQFBgc="
        meta = await request.json()
        assert meta["name"] == "Test Aurora"
        return web.json_response({"id": 3, "code": 1000})

    async def handle_movies_full(request: web.Request) -> web.Response:
        raw = await request.read()
        received_uploads.append(raw)
        return web.json_response({"code": 1000})

    async def handle_movies_current(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000})

    async def handle_led_mode(request: web.Request) -> web.Response:
        if request.method == "POST":
            body = await request.json()
            state["mode"] = body["mode"]
        return web.json_response({"mode": state["mode"], "code": 1000})

    app = web.Application()
    app.router.add_get("/xled/v1/gestalt", handle_gestalt)
    app.router.add_post("/xled/v1/login", handle_login)
    app.router.add_post("/xled/v1/verify", handle_verify)
    app.router.add_post("/xled/v1/movies/new", handle_movies_new)
    app.router.add_post("/xled/v1/movies/full", handle_movies_full)
    app.router.add_post("/xled/v1/movies/current", handle_movies_current)
    app.router.add_get("/xled/v1/led/mode", handle_led_mode)
    app.router.add_post("/xled/v1/led/mode", handle_led_mode)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    client = TwinklyClient(host="127.0.0.1", port=port)
    try:
        payload = bytes(range(150))  # 10 LEDs * 3 bytes * 5 frames
        movie_id = await client.upload_movie(
            name="Test Aurora",
            raw_frames=payload,
            frames_number=5,
            fps=20,
            activate=True,
        )
        assert movie_id == 3
        assert client.auth_token == "AAECAwQFBgc="
        assert len(received_uploads) == 1
        assert received_uploads[0] == payload
        assert await client.get_mode() == "movie"
    finally:
        await client.close()
        await runner.cleanup()


def test_udp_5555_discovery_packet_parsing() -> None:
    """Verify UDP port 5555 discovery response packet parses device name and IP."""
    proto = _TwinklyDiscoveryProtocol()
    # 4 reversed IP bytes + b'OK' + b'Curtain-400\x00'
    packet = bytes([145, 1, 168, 192]) + b"OKCurtain-400\x00"
    proto.datagram_received(packet, ("192.168.1.145", 5555))
    assert proto.found_hosts == {"192.168.1.145": "Curtain-400"}


def test_discovered_device_display_label_with_scene_and_composition() -> None:
    """Verify DiscoveredTwinklyDevice formats scene, composition, and LED count."""
    dev = DiscoveredTwinklyDevice(
        host="192.168.1.145",
        name="Curtain-400",
        mac="40:4c:ca:11:22:33",
        uuid="uuid-curtain-400",
        product_code="TWW400SPP",
        number_of_led=400,
        led_profile="RGB",
        sync_mode="master",
        group_uid="grp_curtain",
        scene_name="Гостиная",
        composition_name="Штора Окно",
    )
    label = dev.display_label
    assert "Curtain-400" in label
    assert "400 RGB" in label
    assert "Сцена: Гостиная" in label
    assert "[Штора Окно: MASTER]" in label
    assert "IP: 192.168.1.145" in label


def test_twinkly_music_dongle_gestalt_and_cloud_parsing() -> None:
    """Verify Twinkly Music dongle (TMD01USB) parses cleanly even with null LED fields and from Cloud."""
    music_gestalt = GestaltInfo.from_dict(
        {
            "product_name": "Twinkly Music",
            "product_code": "TMD01USB",
            "fw_family": "M",
            "device_name": "Music Dongle",
            "mac": "40:4C:CA:AA:BB:CC",
            "uuid": "uuid-music-1",
            "number_of_led": None,
            "led_profile": None,
            "frame_rate": None,
        }
    )
    assert music_gestalt.is_music_dongle is True
    assert music_gestalt.number_of_led == 0
    assert music_gestalt.led_profile == "MUSIC"

    cloud_inv = {
        "devices": [
            {
                "name": "Curtain-400",
                "mac": "404cca112233",
                "uuid": "uuid-curtain",
                "product_code": "TWW400SPP",
                "number_of_led": 400,
            },
            {
                "name": "My Twinkly Music",
                "mac": "404ccaaabbcc",
                "uuid": "uuid-music-1",
                "product_code": "TMD01USB",
                "fw_family": "M",
            },
        ],
        "objects": [],
        "profile": [],
    }
    devs, _, _ = TwinklyCloudClient._parse_cloud_records(cloud_inv)
    assert len(devs) == 2
    music_dev = next(d for d in devs if d.is_music_dongle)
    assert music_dev.name == "My Twinkly Music"
    assert "🎵 My Twinkly Music" in music_dev.display_label
    assert "Twinkly Music" in music_dev.display_label


def test_device_capabilities_matrix() -> None:
    """Verify DeviceCapabilities across Gen I, Gold AWW, Squares Matrix, and Music Dongle."""
    gen1 = GestaltInfo.from_dict(
        {
            "product_code": "TWS175STP",
            "fw_family": "D",
            "number_of_led": 175,
            "led_profile": "RGB",
        }
    )
    caps_gen1 = DeviceCapabilities.from_gestalt(gen1)
    assert caps_gen1.generation == 1
    assert caps_gen1.rt_protocol_version == 1
    assert caps_gen1.supports_light is True
    assert caps_gen1.supports_multi_movies is False
    assert caps_gen1.supports_playlists is False
    assert caps_gen1.supports_music_reactive is False
    assert caps_gen1.supports_color_mode is False

    gold = GestaltInfo.from_dict(
        {
            "product_code": "TWS250GOP",
            "fw_family": "G",
            "number_of_led": 250,
            "led_profile": "AWW",
        }
    )
    caps_gold = DeviceCapabilities.from_gestalt(gold)
    assert caps_gold.generation == 2
    assert caps_gold.color_profile == "AWW"
    assert caps_gold.rt_protocol_version == 3

    squares = GestaltInfo.from_dict(
        {
            "product_code": "TWQ064STW",
            "fw_family": "G",
            "number_of_led": 256,
            "led_profile": "RGB",
        }
    )
    caps_sq = DeviceCapabilities.from_gestalt(squares)
    assert caps_sq.device_category == "wall_matrix"
    assert caps_sq.is_matrix_tiles is True
    assert caps_sq.tile_count == 4

    music = GestaltInfo.from_dict(
        {
            "product_code": "TMD01USB",
            "fw_family": "M",
            "number_of_led": 0,
        }
    )
    caps_music = DeviceCapabilities.from_gestalt(music)
    assert caps_music.device_category == "music_dongle"
    assert caps_music.supports_light is False
    assert caps_music.supports_brightness is False
    assert caps_music.supports_music_reactive is True


def test_udp_v1_packet_and_aww_movie_encoding() -> None:
    """Verify Gen I v1 UDP packet header and AWW Gold Edition movie encoding."""
    token = base64.b64decode("AAECAwQFBgc=")
    frame = bytes([255, 128, 64] * 10)  # 10 RGB LEDs
    pkts = TwinklyRealtimeStreamer.build_v1_packets(token, frame, bytes_per_led=3)
    assert len(pkts) == 1
    assert pkts[0][0] == 1
    assert pkts[0][1:9] == token
    assert pkts[0][9] == 10
    assert pkts[0][10:] == frame

    coords = DeviceLayout.create_default_tree_coordinates(15)
    raw_aww, frames_count, _ = compile_procedural_movie(
        preset="fire_flame",
        coordinates=coords,
        duration_seconds=1.0,
        fps=10,
        bytes_per_led=3,
        color_profile="AWW",
    )
    assert frames_count == 10
    assert len(raw_aww) == 10 * 15 * 3


@pytest.mark.asyncio
async def test_live_endpoint_probing_in_snapshot() -> None:
    """Verify fetch_full_snapshot probes endpoints and disables unsupported features."""

    async def handle_gestalt(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "device_name": "Gen1 String",
                "mac": "AA:11:22:33:44:55",
                "uuid": "uuid-gen1",
                "fw_family": "G",
                "number_of_led": 50,
                "led_profile": "RGB",
                "code": 1000,
            }
        )

    async def handle_login(request: web.Request) -> web.Response:
        return web.json_response({"authentication_token": "AAECAwQFBgc=", "code": 1000})

    async def handle_verify(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000})

    async def handle_ok_mode(request: web.Request) -> web.Response:
        return web.json_response({"mode": "movie", "code": 1000})

    async def handle_not_found(request: web.Request) -> web.Response:
        return web.Response(status=404, text="Not supported")

    app = web.Application()
    app.router.add_get("/xled/v1/gestalt", handle_gestalt)
    app.router.add_post("/xled/v1/login", handle_login)
    app.router.add_post("/xled/v1/verify", handle_verify)
    app.router.add_get("/xled/v1/led/mode", handle_ok_mode)
    app.router.add_get("/xled/v1/movies", handle_not_found)
    app.router.add_get("/xled/v1/playlist", handle_not_found)
    app.router.add_get("/xled/v1/music/drivers", handle_not_found)
    app.router.add_get("/xled/v1/led/color", handle_not_found)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    client = TwinklyClient(host="127.0.0.1", port=port)
    try:
        snap = await client.fetch_full_snapshot()
        assert snap.capabilities.supports_multi_movies is False
        assert snap.capabilities.supports_playlists is False
        assert snap.capabilities.supports_music_reactive is False
        assert snap.capabilities.supports_color_mode is False
    finally:
        await client.close()
        await runner.cleanup()


def test_cloud_deleted_devices_filtered_and_split() -> None:
    """Verify deleted cloud devices are skipped and active ones are kept."""
    cloud_inv = {
        "devices": [
            {
                "name": "Active Garland",
                "mac": "404cca111111",
                "uuid": "uuid-active",
                "product_code": "TWS250SPP",
                "number_of_led": 250,
            },
            {
                "name": "Deleted Old Curtain",
                "mac": "404cca222222",
                "uuid": "uuid-deleted",
                "product_code": "TWW210SPP",
                "deleted": True,
            },
        ],
        "objects": [],
        "profile": [],
    }
    devs, _, _ = TwinklyCloudClient._parse_cloud_records(cloud_inv)
    assert len(devs) == 1
    assert devs[0].name == "Active Garland"


def test_real_cloud_camelcase_and_stale_unlinked_filtering() -> None:
    """Verify camelCase cloud payload parsing and filtering of stale unlinked devices (e.g. Curtain-Left/Right)."""
    cloud_inv = {
        "devices": [
            {
                "id": 2119972,
                "uniqueId": "AC7975BD-3826-4A41-B4CB-5E55D6216F14",
                "family": 1,
                "name": "Curtain-400",
                "firmware": "2.11.0",
                "ip": "192.168.1.194",
                "productCode": "TWW400SPP",
                "mac": "ec:62:60:2e:20:4d",
                "ledCount": 400,
                "ledProfile": "RGBW",
                "created": "2026-11-13T14:54:41Z",
                "updated": "2026-11-13T22:27:44Z",
            },
            {
                "id": 353943,
                "uniqueId": "0C97122F-2A9B-4F78-9A58-8A6C2D171372",
                "family": 5,
                "name": "Twinkly Music",
                "firmware": "2.1.2",
                "ip": "192.168.1.195",
                "productCode": "TMD01USB",
                "mac": "ac:67:b2:41:19:3d",
                "ledCount": 0,
                "ledProfile": "RGB",
                "created": "2020-12-07T10:04:02Z",
                "updated": "2025-12-03T18:45:10Z",
            },
            {
                "id": 353955,
                "uniqueId": "8B8B8D0C-C264-4CB3-A523-213E15D44835",
                "family": 1,
                "name": "Curtain-Left",
                "firmware": "2.9.1",
                "ip": "192.168.1.198",
                "productCode": "TWW210SPP",
                "mac": "98:f4:ab:37:dd:31",
                "ledCount": 210,
                "ledProfile": "RGBW",
                "created": "2020-12-07T10:11:06Z",
                "updated": "2026-02-14T09:25:26Z",
            },
            {
                "id": 359257,
                "uniqueId": "55281F63-BAC4-4854-A158-FC2B76933158",
                "family": 1,
                "name": "Curtain-Right",
                "firmware": "2.9.1",
                "ip": "192.168.1.199",
                "productCode": "TWW210SPP",
                "mac": "98:f4:ab:3d:ba:e1",
                "ledCount": 210,
                "ledProfile": "RGBW",
                "created": "2020-12-08T14:22:37Z",
                "updated": "2026-02-14T18:48:49Z",
            },
            {
                "id": 400067,
                "uniqueId": "472BC005-1D3B-4315-AFF6-ED689A937FE7",
                "family": 1,
                "name": "String-Kitchen",
                "firmware": "2.11.0",
                "ip": "192.168.1.197",
                "productCode": "TWS250SPP",
                "mac": "fc:f5:c4:7a:08:fd",
                "ledCount": 250,
                "ledProfile": "RGBW",
                "created": "2020-12-19T14:46:35Z",
                "updated": "2026-11-13T22:27:43Z",
            },
            {
                "id": 410523,
                "uniqueId": "9FC35E58-062A-43A6-A2F5-62AD29272B96",
                "family": 1,
                "name": "String",
                "firmware": "2.11.0",
                "ip": "192.168.1.196",
                "productCode": "TWS250SPP",
                "mac": "fc:f5:c4:79:80:dd",
                "ledCount": 250,
                "ledProfile": "RGBW",
                "created": "2020-12-23T10:52:25Z",
                "updated": "2026-11-13T18:35:27Z",
            },
        ],
        "objects": [
            {"name": "Curtain-400", "created": "2026-11-13T14:54:41Z"},
            {"name": "Twinkly Music", "created": "2026-11-13T17:05:59Z"},
            {"name": "Curtain-Left", "created": "2026-11-13T18:14:06Z"},
            {"name": "Curtain-Right", "created": "2026-11-13T18:14:06Z"},
            {"name": "String-Kitchen", "created": "2026-11-13T18:14:07Z"},
            {"name": "String", "created": "2026-11-13T18:23:44Z"},
        ],
        "profile": [],
    }
    devs, _, _ = TwinklyCloudClient._parse_cloud_records(cloud_inv)
    names = [d.name for d in devs]
    assert names == ["Curtain-400", "Twinkly Music", "String-Kitchen", "String"]
    string_dev = next(d for d in devs if d.name == "String")
    assert string_dev.number_of_led == 250
    assert string_dev.led_profile == "RGBW"
    assert string_dev.product_code == "TWS250SPP"
    music_dev = next(d for d in devs if d.name == "Twinkly Music")
    assert music_dev.is_music_dongle is True
    assert music_dev.host == "192.168.1.195"
    assert music_dev.online is True


@pytest.mark.asyncio
async def test_gen2_garland_keeps_all_13_capabilities_when_sync_404() -> None:
    """Verify Gen II garland (TWS250SPP hwVersion 100) retains all 13 capabilities and software sync when /xled/v1/sync returns 404."""

    async def handle_gestalt(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "device_name": "String-Kitchen",
                "product_code": "TWS250SPP",
                "hardware_version": "100",
                "fw_family": "G",
                "mac": "fc:f5:c4:7a:08:fd",
                "uuid": "472BC005-1D3B-4315-AFF6-ED689A937FE7",
                "number_of_led": 250,
                "led_profile": "RGBW",
                "bytes_per_led": 4,
                "code": 1000,
            }
        )

    async def handle_login(request: web.Request) -> web.Response:
        return web.json_response({"authentication_token": "AAECAwQFBgc=", "code": 1000})

    async def handle_verify(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000})

    async def handle_ok(request: web.Request) -> web.Response:
        return web.json_response({"mode": "off", "code": 1000})

    async def handle_sync_404(request: web.Request) -> web.Response:
        return web.Response(status=404, text="Not Found")

    app = web.Application()
    app.router.add_get("/xled/v1/gestalt", handle_gestalt)
    app.router.add_post("/xled/v1/login", handle_login)
    app.router.add_post("/xled/v1/verify", handle_verify)
    app.router.add_get("/xled/v1/led/mode", handle_ok)
    app.router.add_get("/xled/v1/led/out/brightness", handle_ok)
    app.router.add_get("/xled/v1/led/color", handle_ok)
    app.router.add_get("/xled/v1/sync", handle_sync_404)
    app.router.add_post("/xled/v1/sync", handle_sync_404)
    app.router.add_get("/xled/v1/movies", handle_ok)
    app.router.add_get("/xled/v1/playlist", handle_ok)
    app.router.add_get("/xled/v1/music/drivers", handle_ok)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    client = TwinklyClient(host="127.0.0.1", port=port)
    try:
        snap = await client.fetch_full_snapshot()
        caps = snap.capabilities
        assert caps.generation == 2
        assert caps.supports_light is True
        assert caps.supports_brightness is True
        assert caps.supports_color_mode is True
        assert caps.supports_multi_movies is True
        assert caps.supports_playlists is True
        assert caps.supports_music_reactive is True
        assert caps.supports_sync_group is True
        assert caps.supports_rt_streaming is True

        # Verify software sync fallback works cleanly even when /xled/v1/sync returns 404
        await client.set_sync(mode="slave", group_uid="grp_kitchen", master_uid="uuid_master", slave_id=1)
        sync_state = await client.get_sync()
        assert sync_state.is_slave is True
        assert sync_state.group_uid == "grp_kitchen"

        await client.set_sync(mode="none")
        sync_reset = await client.get_sync()
        assert sync_reset.mode == "none"
    finally:
        await client.close()
        await runner.cleanup()


@pytest.mark.asyncio
async def test_connection_and_auth_errors_not_masked_as_off() -> None:
    """Verify get_mode() and fetch_full_snapshot() propagate connection/auth errors instead of returning 'off'."""
    dead_client = TwinklyClient(host="127.0.0.1", port=1, timeout=0.5)
    try:
        with pytest.raises(TwinklyConnectionError):
            await dead_client.get_mode()
    finally:
        await dead_client.close()

    # Also test /verify returning HTTP 401 raises TwinklyAuthError and clears tokens
    async def handle_login(request: web.Request) -> web.Response:
        return web.json_response({"authentication_token": "AAECAwQFBgc=", "code": 1000})

    async def handle_verify_fail(request: web.Request) -> web.Response:
        return web.Response(status=401, text="Bad challenge response")

    app = web.Application()
    app.router.add_post("/xled/v1/login", handle_login)
    app.router.add_post("/xled/v1/verify", handle_verify_fail)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    auth_client = TwinklyClient(host="127.0.0.1", port=port)
    try:
        with pytest.raises(TwinklyAuthError):
            await auth_client.authenticate()
        assert auth_client.auth_token is None
        assert auth_client.raw_token is None
    finally:
        await auth_client.close()
        await runner.cleanup()


@pytest.mark.asyncio
async def test_concurrent_401_refreshes_token_once() -> None:
    """Verify concurrent 401 responses under _auth_lock only trigger one re-login."""
    login_count = 0

    async def handle_login(request: web.Request) -> web.Response:
        nonlocal login_count
        login_count += 1
        tok = base64.b64encode(f"tok{login_count:05d}".encode()).decode()
        return web.json_response({"authentication_token": tok, "code": 1000})

    async def handle_verify(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000})

    expected_tok = base64.b64encode(b"tok00002").decode()

    async def handle_mode(request: web.Request) -> web.Response:
        if request.headers.get("X-Auth-Token") != expected_tok:
            return web.Response(status=401, text="Expired")
        return web.json_response({"mode": "movie", "code": 1000})

    app = web.Application()
    app.router.add_post("/xled/v1/login", handle_login)
    app.router.add_post("/xled/v1/verify", handle_verify)
    app.router.add_get("/xled/v1/led/mode", handle_mode)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    client = TwinklyClient(host="127.0.0.1", port=port)
    try:
        await client.authenticate()
        assert login_count == 1
        modes = await asyncio.gather(
            client.get_mode(), client.get_mode(), client.get_mode()
        )
        assert modes == ["movie", "movie", "movie"]
        assert login_count == 2  # Only ONE re-login across all 3 concurrent 401s
    finally:
        await client.close()
        await runner.cleanup()


@pytest.mark.asyncio
async def test_set_sync_and_upload_movie_do_not_swallow_real_errors() -> None:
    """Verify set_sync and upload_movie propagate 500/flash errors instead of blindly falling back."""
    gen1_called = False

    async def handle_gestalt(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "product_code": "TWS250SPP",
                "fw_family": "G",
                "number_of_led": 10,
                "led_profile": "RGB",
                "code": 1000,
            }
        )

    async def handle_login(request: web.Request) -> web.Response:
        return web.json_response({"authentication_token": "AAECAwQFBgc=", "code": 1000})

    async def handle_verify(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000})

    async def handle_sync_500(request: web.Request) -> web.Response:
        return web.Response(status=500, text="Internal failure")

    async def handle_movies_new_ok(request: web.Request) -> web.Response:
        return web.json_response({"id": 1, "code": 1000})

    async def handle_movies_full_507(request: web.Request) -> web.Response:
        return web.Response(status=507, text="Flash Full")

    async def handle_gen1_movie(request: web.Request) -> web.Response:
        nonlocal gen1_called
        gen1_called = True
        return web.json_response({"code": 1000})

    app = web.Application()
    app.router.add_get("/xled/v1/gestalt", handle_gestalt)
    app.router.add_post("/xled/v1/login", handle_login)
    app.router.add_post("/xled/v1/verify", handle_verify)
    app.router.add_post("/xled/v1/sync", handle_sync_500)
    app.router.add_post("/xled/v1/movies/new", handle_movies_new_ok)
    app.router.add_post("/xled/v1/movies/full", handle_movies_full_507)
    app.router.add_post("/xled/v1/led/movie/full", handle_gen1_movie)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    client = TwinklyClient(host="127.0.0.1", port=port)
    try:
        with pytest.raises(TwinklyError) as exc_sync:
            await client.set_sync(mode="master", group_uid="g1")
        assert exc_sync.value.http_status == 500

        with pytest.raises(TwinklyError) as exc_up:
            await client.upload_movie("Test", b"\x00" * 30, frames_number=1, fps=10)
        assert exc_up.value.http_status == 507
        assert gen1_called is False
    finally:
        await client.close()
        await runner.cleanup()


def test_movie_encoder_validation_and_full_uid_uniqueness() -> None:
    """Verify full-payload UID hashing prevents collisions past 4KB and custom frame validation works."""
    coords = DeviceLayout.create_default_tree_coordinates(40)
    # 5s @ 20fps = 100 frames * 120 bytes = 12,000 bytes (> 4096 bytes)
    _, count1, uid1 = compile_procedural_movie(
        "rainbow_wave", coords, duration_seconds=5.0, fps=20
    )
    _, count2, uid2 = compile_procedural_movie(
        "rainbow_wave", coords, duration_seconds=10.0, fps=20
    )
    assert count1 == 100
    assert count2 == 200
    assert uid1 != uid2

    # Custom frame validation rejects mismatched LED counts
    with pytest.raises(ValueError):
        compile_custom_frames_movie([], bytes_per_led=3)
    with pytest.raises(ValueError):
        compile_custom_frames_movie([[[1, 2, 3]]], bytes_per_led=3, expected_led_count=5)

    # Effect param clamping handles invalid/NaN values safely
    cleaned = validate_effect_params(
        {"speed": float("nan"), "scale": 99.0, "primary_color": "invalid"}
    )
    assert cleaned["speed"] == 1.0
    assert cleaned["scale"] == 5.0
    assert cleaned["primary_color"] == "#ff007f"

    # UDP v3 fragment overflow raises ValueError rather than wrapping byte
    with pytest.raises(ValueError):
        TwinklyRealtimeStreamer.build_v3_packets(b"\x01" * 8, b"\x00" * (257 * 900))


def test_discovery_ip_validation() -> None:
    """Verify discovery protocol rejects multicast and unspecified IPs."""
    proto = _TwinklyDiscoveryProtocol()
    proto.datagram_received(b"\x00\x00\x00\x00OKBad", ("224.0.0.1", 5555))
    proto.datagram_received(b"\x00\x00\x00\x00OKZero", ("0.0.0.0", 5555))
    proto.datagram_received(b"\x91\x01\xa8\xc0OKTree\x00", ("192.168.1.145", 5555))
    assert proto.found_hosts == {"192.168.1.145": "Tree"}


@pytest.mark.asyncio
async def test_music_drivers_unique_ids_sets_and_controls() -> None:
    """Verify Gen II /xled/v1/music/drivers (unique_ids), driversets, auto mode, and next."""
    received: dict[str, Any] = {}

    async def handle_login(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000, "authentication_token": base64.b64encode(b"12345678").decode()})

    async def handle_verify(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000})

    async def handle_music_enabled(request: web.Request) -> web.Response:
        if request.method == "POST":
            received["enabled"] = await request.json()
            return web.json_response({"code": 1000})
        return web.json_response({"code": 1000, "enabled": 1, "active": 1, "mode": "auto", "auto_mode": "on"})

    async def handle_music_drivers(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "code": 1000,
                "drivers_number": 3,
                "unique_ids": [
                    "00000000-0000-0000-0000-000000000001",
                    "00000000-0000-0000-0000-000000000002",
                    "11111111-2222-3333-4444-55555555abcd",
                ],
            }
        )

    async def handle_music_driver_current(request: web.Request) -> web.Response:
        if request.method == "POST":
            received["driver"] = await request.json()
            return web.json_response({"code": 1000})
        return web.json_response({"code": 1000, "unique_id": "00000000-0000-0000-0000-000000000002"})

    async def handle_music_sets(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "code": 1000,
                "current": 1,
                "count": 2,
                "driversets": [
                    {"id": 0, "count": 2, "unique_ids": ["00000000-0000-0000-0000-000000000001"]},
                    {"id": 1, "count": 1, "unique_ids": ["00000000-0000-0000-0000-000000000002"]},
                ],
            }
        )

    async def handle_music_sets_current(request: web.Request) -> web.Response:
        if request.method == "POST":
            received["driverset"] = await request.json()
            return web.json_response({"code": 1000})
        return web.json_response({"code": 1000, "driverset_id": 1})

    async def handle_music_next(request: web.Request) -> web.Response:
        received["next"] = True
        return web.json_response({"code": 1000})

    async def handle_mode(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000, "mode": "music"})

    app = web.Application()
    app.router.add_post("/xled/v1/login", handle_login)
    app.router.add_post("/xled/v1/verify", handle_verify)
    app.router.add_get("/xled/v1/music/enabled", handle_music_enabled)
    app.router.add_post("/xled/v1/music/enabled", handle_music_enabled)
    app.router.add_get("/xled/v1/music/drivers", handle_music_drivers)
    app.router.add_get("/xled/v1/music/drivers/current", handle_music_driver_current)
    app.router.add_post("/xled/v1/music/drivers/current", handle_music_driver_current)
    app.router.add_get("/xled/v1/music/drivers/sets", handle_music_sets)
    app.router.add_get("/xled/v1/music/drivers/sets/current", handle_music_sets_current)
    app.router.add_post("/xled/v1/music/drivers/sets/current", handle_music_sets_current)
    app.router.add_post("/xled/v1/music/drivers/next", handle_music_next)
    app.router.add_post("/xled/v1/led/mode", handle_mode)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    try:
        client = TwinklyClient("127.0.0.1", port=port)
        state = await client.get_music_state(require_online=True)
        assert len(state.drivers) == 3
        assert state.drivers[0].name == "VU meter"
        assert state.drivers[1].name == "Beat Hue"
        assert state.current_driver_id == 1
        assert state.current_driverset_id == 1
        assert len(state.driversets) == 2
        assert state.driversets[0].name == "Dance"
        assert state.driversets[1].name == "Classic"

        await client.set_music_driverset(0)
        assert received["driverset"] == {"driverset_id": 0}
        await client.set_music_auto_mode(True)
        assert received["enabled"]["mode"] == "auto"
        await client.next_music_driver()
        assert received["next"] is True
        await client.close()
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_hardware_timer_get_and_set() -> None:
    """Verify /xled/v1/timer GET/POST parsing and disabled state."""
    stored: dict[str, Any] = {"code": 1000, "time_now": 3600, "time_on": -1, "time_off": -1}

    async def handle_login(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000, "authentication_token": base64.b64encode(b"abcdefgh").decode()})

    async def handle_verify(request: web.Request) -> web.Response:
        return web.json_response({"code": 1000})

    async def handle_timer(request: web.Request) -> web.Response:
        if request.method == "POST":
            body = await request.json()
            stored.update(body)
            return web.json_response({"code": 1000})
        return web.json_response(stored)

    app = web.Application()
    app.router.add_post("/xled/v1/login", handle_login)
    app.router.add_post("/xled/v1/verify", handle_verify)
    app.router.add_get("/xled/v1/timer", handle_timer)
    app.router.add_post("/xled/v1/timer", handle_timer)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    try:
        client = TwinklyClient("127.0.0.1", port=port)
        t0 = await client.get_timer()
        assert t0.enabled is False
        assert t0.time_on == -1

        await client.set_timer(time_on=18 * 3600, time_off=23 * 3600, time_now=12 * 3600)
        t1 = await client.get_timer()
        assert t1.enabled is True
        assert t1.time_on == 64800
        assert t1.time_off == 82800
        assert t1.time_now == 43200
        await client.close()
    finally:
        await runner.cleanup()


def test_three_fit_modes_and_contain_air_borders() -> None:
    """Verify cover, contain (dark air borders outside [0,1]), and stretch coordinate mapping."""
    from custom_components.twinkly_pro.twinkly_client import (
        compile_2d_grid_movie,
        generate_effect_frame,
        map_coordinates,
    )

    # Tall rectangular curtain: width=1.0, height=3.0 (aspect 1:3)
    coords = [
        LedCoordinate(x=0.0, y=0.0),
        LedCoordinate(x=1.0, y=0.0),
        LedCoordinate(x=0.5, y=1.5),
        LedCoordinate(x=0.0, y=3.0),
        LedCoordinate(x=1.0, y=3.0),
    ]
    stretch = map_coordinates(coords, "stretch")
    assert all(m[3] for m in stretch)
    assert stretch[0][1] == pytest.approx(0.0)
    assert stretch[3][1] == pytest.approx(1.0)

    cover = map_coordinates(coords, "cover")
    assert all(m[3] for m in cover)
    assert cover[0][1] == pytest.approx(0.0)
    assert cover[3][1] == pytest.approx(1.0)

    contain = map_coordinates(coords, "contain")
    # Center LED is inside square [0,1], top/bottom edges are "air" (out of bounds)
    assert contain[2][3] is True
    assert contain[0][3] is False
    assert contain[3][3] is False

    frame = generate_effect_frame("rainbow_wave", contain, phase=0.2, bytes_per_led=3)
    assert frame[0:3] == b"\x00\x00\x00"  # bottom air pixel is unlit
    assert frame[6:9] != b"\x00\x00\x00"  # center pixel is lit
    assert frame[9:12] == b"\x00\x00\x00"  # top air pixel is unlit

    # 2D grid projection honors contain borders too
    grid = [[(255, 0, 0), (255, 0, 0)], [(0, 0, 255), (0, 0, 255)]]
    raw, frames, uid = compile_2d_grid_movie([grid], coords, fps=20, fit_mode="contain")
    assert frames == 1
    assert len(raw) == 5 * 3
    assert raw[0:3] == b"\x00\x00\x00"
    assert len(uid) == 36


def test_all_80_presets_compile_cleanly() -> None:
    """Verify every single preset in KNOWN_PRESETS (80 total) compiles without errors."""
    from custom_components.twinkly_pro.twinkly_client import KNOWN_PRESETS

    assert len(KNOWN_PRESETS) == 80
    coords = DeviceLayout.create_default_tree_coordinates(32)
    for preset in sorted(KNOWN_PRESETS):
        raw, frames, uid = compile_procedural_movie(
            preset=preset,
            coordinates=coords,
            duration_seconds=1.0,
            fps=10,
            bytes_per_led=3,
            fit_mode="cover",
        )
        assert frames == 10
        assert len(raw) == 10 * 32 * 3
        assert len(uid) == 36


def test_movie_cache_persistence_all_modes_and_lru(tmp_path: Any) -> None:
    """Verify TwinklyMovieCache persists to disk, caches all 3 fit modes, and evicts LRU."""
    from custom_components.twinkly_pro.twinkly_client import TwinklyMovieCache

    cache = TwinklyMovieCache(tmp_path, max_bytes=1024 * 1024)
    coords = DeviceLayout.create_default_tree_coordinates(20)
    results = cache.compile_and_cache_all_modes(
        mac="aa:bb:cc:dd:ee:ff",
        coordinates=coords,
        bytes_per_led=3,
        color_profile="RGB",
        effect_id="gallery_snow",
        preset="snow",
        fps=10,
        duration=1.0,
        params={"speed": 1.0, "scale": 1.0},
    )
    assert set(results.keys()) == {"cover", "contain", "stretch"}

    # Re-open cache from disk and verify persistence + index listing
    reloaded = TwinklyMovieCache(tmp_path, max_bytes=1024 * 1024)
    lh_entry = reloaded.get(results["stretch"].key)
    assert lh_entry is not None
    assert lh_entry.raw_bytes == results["stretch"].raw_bytes
    assert reloaded.stats()["entries"] == 3

    listed = reloaded.list_cached_effect_keys(
        "aa:bb:cc:dd:ee:ff", results["stretch"].metadata["layout_hash"]
    )
    assert listed == {"gallery_snow": ["contain", "cover", "stretch"]}

    # Verify LRU eviction removes oldest items when exceeding max_bytes (1 MB minimum)
    tiny_cache = TwinklyMovieCache(tmp_path / "lru", max_bytes=1024 * 1024)
    blob = b"\x01" * (600 * 1024)
    tiny_cache.put("k1", blob, 10, 10, "u1", {"mac": "aa"})
    tiny_cache.put("k2", blob, 10, 10, "u2", {"mac": "aa"})
    assert tiny_cache.get("k1") is None
    assert tiny_cache.get("k2") is not None


@pytest.mark.asyncio
async def test_cloud_effects_catalog_sync_and_packs() -> None:
    """Verify v0.8.1 cloud sync prioritizes v4 animated .gif previews, parses layoutType/userAttributes, and auto-generates packs with zero 404s."""
    from custom_components.twinkly_pro.twinkly_client import (
        ALL_GALLERY_TAGS,
        CURATED_EFFECT_PACKS,
        KNOWN_PRESETS,
    )

    assert len(CURATED_EFFECT_PACKS) >= 10
    assert len(CURATED_GALLERY_TEMPLATES) >= 80
    assert len(ALL_GALLERY_TAGS) >= 15
    for tpl in CURATED_GALLERY_TEMPLATES:
        assert tpl["preset"] in KNOWN_PRESETS
        assert tpl["render_style"] in ("hd_shader", "pixel_matrix", "fine_particles")

    async def handle_users_me(request: web.Request) -> web.Response:
        return web.json_response({"id": "user42", "name": "Owner"})

    async def handle_objects(request: web.Request) -> web.Response:
        return web.json_response([{"id": "obj7", "name": "Living Room"}])

    async def handle_devices(request: web.Request) -> web.Response:
        return web.json_response({"devices": []})

    async def handle_installations(request: web.Request) -> web.Response:
        return web.json_response({"installations": []})

    async def handle_v4_source(request: web.Request) -> web.Response:
        if request.query.get("all") == "true":
            return web.json_response(
                {
                    "effects": [
                        {
                            "uuid": "u-store-2",
                            "name": "Frozen Auroras",
                            "type": "MEDIA",
                            "category": "store",
                            "tags": ["Frozen", "Christmas"],
                            "previews": {
                                "default": "https://cdn.example.com/aurora.gif",
                            },
                        },
                        {
                            "uuid": "u-store-3",
                            "name": "Reindeer",
                            "type": "MEDIA",
                            "category": "store",
                            "tags": ["Christmas"],
                            "previews": {
                                "default": "https://cdn.example.com/reindeer.gif",
                            },
                        },
                    ]
                }
            )
        return web.json_response(
            {
                "effects": [
                    {
                        "uuid": "u-custom-1",
                        "name": "Ukraine - 1",
                        "type": "MEDIA",
                        "category": "default",
                        "userAttributes": {"custom": True, "favorite": True},
                        "geometryType": "curtain",
                        "tags": ["Celebration"],
                        "ledProfiles": ["RGB", "RGBW"],
                        "layoutTypes": ["2d"],
                        "previews": {
                            "default": "https://cdn.example.com/ukraine1.gif",
                        },
                        "fps": 20,
                    },
                    {
                        "uuid": "u-store-1",
                        "name": "Winter Blizzard",
                        "type": "JS",
                        "category": "store",
                        "section": "downloaded",
                        "tags": ["Christmas"],
                        "previews": {
                            "2d": {
                                "RGB": {
                                    "animated": "https://cdn.example.com/blizzard.mp4",
                                    "static": "https://cdn.example.com/blizzard.png",
                                }
                            }
                        },
                    },
                ]
            }
        )

    async def handle_v2_source(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "effects": [
                    {
                        "uuid": "u-store-1",
                        "name": "Winter Blizzard (v2 dup)",
                        "type": "JS",
                        "category": "store",
                        "tags": ["Ambience"],
                    },
                    {
                        "uuid": "u-store-2",
                        "name": "Frozen Auroras",
                        "type": "MEDIA",
                        "category": "store",
                        "layoutType": "2d",
                        "tags": ["Frozen"],
                        "imageUrl": "https://cdn.example.com/aurora.jpg",
                    },
                ]
            }
        )

    async def handle_empty_list(request: web.Request) -> web.Response:
        return web.json_response({"items": []})

    app = web.Application()
    app.router.add_get("/v2/users/me", handle_users_me)
    app.router.add_get("/v2/devices", handle_devices)
    app.router.add_get("/v2/objects", handle_objects)
    app.router.add_get("/v3/installations", handle_installations)
    app.router.add_get("/v4/effects/source", handle_v4_source)
    app.router.add_get("/v4/effects/source/store", handle_empty_list)
    app.router.add_get("/v4/effects/source/shared/top", handle_empty_list)
    app.router.add_get("/v4/effects/bundles", handle_empty_list)
    app.router.add_get("/v2/effects/source", handle_v2_source)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    import custom_components.twinkly_pro.twinkly_client.cloud as cloud_mod
    old_base = cloud_mod.TWINKLY_CLOUD_BASE
    cloud_mod.TWINKLY_CLOUD_BASE = f"http://127.0.0.1:{port}/v2"
    try:
        cloud = TwinklyCloudClient()
        secret_tok = "fake-bearer-secret-token"
        cloud.set_token(secret_tok)
        res = await cloud.fetch_cloud_effects_catalog(verbose_log=True)
        assert res["authenticated"] is True
        by_id = {e["id"]: e for e in res["cloud_effects"]}
        assert set(by_id.keys()) == {"cloud_u-custom-1", "cloud_u-store-1", "cloud_u-store-2", "cloud_u-store-3"}

        custom_eff = by_id["cloud_u-custom-1"]
        assert custom_eff["is_user_custom"] is True
        assert custom_eff["cloud_favorite"] is True
        assert custom_eff["geometry_type"] == "curtain"
        assert custom_eff["preview_url"] == "https://cdn.example.com/ukraine1.gif"
        assert custom_eff["preset"] == "horizontal_flag"
        assert "Custom" in custom_eff["tags"]

        # Deduplication prefers /v4 record and merges /v2 tags
        store1 = by_id["cloud_u-store-1"]
        assert store1["name"] == "Winter Blizzard"
        assert store1["video_url"] == "https://cdn.example.com/blizzard.mp4"
        assert store1["preview_url"] == "https://cdn.example.com/blizzard.png"
        assert "Christmas" in store1["tags"] and "Ambience" in store1["tags"]
        assert store1["cloud_section"] == "downloaded"

        # /v4 .gif wins over /v2 .jpg and singular layoutType is preserved
        store2 = by_id["cloud_u-store-2"]
        assert store2["preview_url"] == "https://cdn.example.com/aurora.gif"
        assert "2d" in store2["layout_types"]

        # Zero 404 calls
        diag = res["diagnostics"]
        assert all(code == 200 for code in diag["endpoints_probed"].values())
        assert diag["with_gif_preview"] == 3
        assert diag["with_video_preview"] == 1
        assert diag["with_any_preview"] == 4
        assert diag["user_custom_count"] == 1
        assert len(diag["custom_effects_sample"]) == 1
        assert diag["custom_effects_sample"][0]["name"] == "Ukraine - 1"
        assert diag["custom_effects_sample"][0]["preview_ext"] == ".gif"
        assert "https://" not in str(diag["custom_effects_sample"])
        assert diag["static_or_missing_sample"] == []
        assert "store" in diag["categories_found"]
        assert "MEDIA" in diag["types_found"] and "JS" in diag["types_found"]
        assert secret_tok not in str(diag)

        # Auto-generated cloud packs include user custom uploads pack and tag packs (>= 2 items)
        packs_by_id = {p["id"]: p for p in res["cloud_packs"]}
        assert "cloud_pack_my_uploads" in packs_by_id
        assert packs_by_id["cloud_pack_my_uploads"]["effect_ids"] == ["cloud_u-custom-1"]
        assert "cloud_pack_christmas" in packs_by_id
        assert len(packs_by_id["cloud_pack_christmas"]["effect_ids"]) == 3
        assert "/v4/effects/source?all=true&fields=meta" in diag["ok_endpoints"]
        await cloud.close()
    finally:
        cloud_mod.TWINKLY_CLOUD_BASE = old_base
        await runner.cleanup()


@pytest.mark.asyncio
async def test_cloud_compile_effect_inline_and_polling() -> None:
    """Verify compile_cloud_effect() sends gzip+base64 coords, maps fitMode, polls builds, and strips 46B header."""
    import base64
    import gzip
    import json

    captured_payloads: list[dict[str, Any]] = []
    poll_calls = 0

    raw_expected_immediate = bytes([10, 20, 30, 40, 50, 60] * 2)  # 2 frames * 2 RGB LEDs * 3 B = 12 B
    header_46 = b"\xAA" * 46
    raw_expected_polled = bytes([1, 2, 3, 4, 5, 6] * 3)  # 3 frames * 2 LEDs * 3 B = 18 B

    async def handle_build_inline(request: web.Request) -> web.Response:
        body = await request.json()
        captured_payloads.append(body)
        if body["sourceUUID"] == "src-immediate":
            return web.json_response(
                {
                    "buildId": "b-imm",
                    "compiledEffect": {
                        "id": "comp-imm",
                        "frameSize": 6,
                        "framesCount": 2,
                        "fps": 20,
                    },
                }
            )
        return web.json_response({"buildId": "b-poll", "compiledEffect": None})

    async def handle_build_poll(request: web.Request) -> web.Response:
        nonlocal poll_calls
        poll_calls += 1
        return web.json_response(
            {
                "status": "SUCCEEDED",
                "compiledEffect": {
                    "id": "comp-poll",
                    "frameSize": 6,
                    "framesCount": 3,
                    "fps": 15,
                },
            }
        )

    async def handle_bin_v3(request: web.Request) -> web.Response:
        cid = request.match_info["cid"]
        if cid == "comp-imm":
            return web.Response(body=header_46 + raw_expected_immediate, content_type="application/octet-stream")
        return web.Response(status=404)

    async def handle_bin_v2(request: web.Request) -> web.Response:
        cid = request.match_info["cid"]
        if cid == "comp-poll":
            return web.Response(body=header_46 + raw_expected_polled, content_type="application/octet-stream")
        return web.Response(status=404)

    app = web.Application()
    app.router.add_post("/v3/effects/build/inline", handle_build_inline)
    app.router.add_get("/v3/effects/build/{bid}", handle_build_poll)
    app.router.add_get("/v3/effects/compiled/inline/{cid}/binary", handle_bin_v3)
    app.router.add_get("/v2/effects/compiled/{cid}/binary", handle_bin_v2)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    import custom_components.twinkly_pro.twinkly_client.cloud as cloud_mod
    old_base = cloud_mod.TWINKLY_CLOUD_BASE
    cloud_mod.TWINKLY_CLOUD_BASE = f"http://127.0.0.1:{port}/v2"
    try:
        cloud = TwinklyCloudClient()
        cloud.set_token("tok-123")
        coords = [LedCoordinate(x=0.0, y=0.0, z=0.0), LedCoordinate(x=1.0, y=1.0, z=0.0)]

        # 1. Immediate compiledEffect + cover->CROP
        raw1, fc1, fps1, cid1 = await cloud.compile_cloud_effect(
            source_uuid="src-immediate",
            coordinates=coords,
            led_profile="RGB",
            fps=20,
            fit_mode="cover",
            cloud_type="MEDIA",
        )
        assert raw1 == raw_expected_immediate
        assert fc1 == 2 and fps1 == 20 and cid1 == "comp-imm"
        assert captured_payloads[0]["params"]["mode"] == "CROP"
        decoded_coords = json.loads(
            gzip.decompress(base64.b64decode(captured_payloads[0]["layout"]["coords"])).decode("utf-8")
        )
        assert len(decoded_coords) == 2 and decoded_coords[1]["x"] == 1.0

        # 2. Async polling + contain->FIT + fallback to /v2 binary endpoint
        raw2, fc2, fps2, cid2 = await cloud.compile_cloud_effect(
            source_uuid="src-poll",
            coordinates=coords,
            led_profile="RGB",
            fps=15,
            fit_mode="contain",
            cloud_type="MEDIA",
        )
        assert poll_calls == 1
        assert raw2 == raw_expected_polled
        assert fc2 == 3 and fps2 == 15 and cid2 == "comp-poll"
        assert captured_payloads[1]["params"]["mode"] == "FIT"

        # 3. stretch->STRETCH
        await cloud.compile_cloud_effect(
            source_uuid="src-immediate",
            coordinates=coords,
            led_profile="RGB",
            fps=20,
            fit_mode="stretch",
            cloud_type="MEDIA",
        )
        assert captured_payloads[2]["params"]["mode"] == "STRETCH"
        await cloud.close()
    finally:
        cloud_mod.TWINKLY_CLOUD_BASE = old_base
        await runner.cleanup()


@pytest.mark.asyncio
async def test_cloud_download_preview_auth_rules() -> None:
    """Verify download_preview omits Authorization on presigned URLs and only retries on *.twinkly.com."""
    seen_headers: list[tuple[str, bool]] = []

    async def handle_s3(request: web.Request) -> web.Response:
        has_auth = "Authorization" in request.headers
        seen_headers.append(("s3", has_auth))
        if has_auth:
            return web.Response(status=400, text="InvalidArgument: Authorization not supported")
        return web.Response(body=b"GIF89a-fake", content_type="image/gif")

    async def handle_twinkly_auth(request: web.Request) -> web.Response:
        has_auth = "Authorization" in request.headers
        seen_headers.append(("twinkly", has_auth))
        if not has_auth:
            return web.Response(status=401)
        return web.Response(body=b"\x89PNG-fake", content_type="image/png")

    app = web.Application()
    app.router.add_get("/presigned.gif", handle_s3)
    app.router.add_get("/protected.png", handle_twinkly_auth)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    import custom_components.twinkly_pro.twinkly_client.cloud as cloud_mod
    old_is_twinkly = cloud_mod._is_twinkly_host
    try:
        cloud = TwinklyCloudClient()
        cloud.set_token("tok-secret")

        # Presigned S3 URL: must NOT include Authorization
        res_s3 = await cloud.download_preview(f"http://127.0.0.1:{port}/presigned.gif")
        assert res_s3 == (b"GIF89a-fake", ".gif")
        assert seen_headers[0] == ("s3", False)

        # Protected Twinkly host: first attempt without auth -> 401, retry WITH auth -> 200
        cloud_mod._is_twinkly_host = lambda url: "protected.png" in url
        res_tw = await cloud.download_preview(f"http://127.0.0.1:{port}/protected.png")
        assert res_tw == (b"\x89PNG-fake", ".png")
        assert seen_headers[1] == ("twinkly", False)
        assert seen_headers[2] == ("twinkly", True)

        # Non-Twinkly host returning 401: must NOT retry with Bearer token
        seen_headers.clear()
        cloud_mod._is_twinkly_host = lambda url: False
        res_ext = await cloud.download_preview(f"http://127.0.0.1:{port}/protected.png")
        assert res_ext is None
        assert seen_headers == [("twinkly", False)]

        await cloud.close()
    finally:
        cloud_mod._is_twinkly_host = old_is_twinkly
        await runner.cleanup()


@pytest.mark.asyncio
async def test_rt_streamer_raw_frames_stream() -> None:
    """Verify TwinklyRealtimeStreamer.start_raw_frames_stream slices and streams compiled frames."""
    from unittest.mock import AsyncMock, MagicMock
    from custom_components.twinkly_pro.twinkly_client.models import GestaltInfo
    from custom_components.twinkly_pro.twinkly_client.rt_udp import (
        RT_STATE_RUNNING,
        RT_STATE_STOPPED,
        TwinklyRealtimeStreamer,
    )

    mock_client = MagicMock()
    mock_client.host = "127.0.0.1"
    mock_client.raw_token = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    mock_client.get_mode = AsyncMock(return_value="movie")
    mock_client.set_mode = AsyncMock()
    mock_client.get_gestalt = AsyncMock(
        return_value=GestaltInfo(number_of_led=2, led_profile="RGB", bytes_per_led=3)
    )

    sent_frames: list[bytes] = []
    streamer = TwinklyRealtimeStreamer(mock_client)

    async def fake_send(frame_bytes: bytes, rt_version: int = 3, bytes_per_led: int = 3) -> bool:
        sent_frames.append(frame_bytes)
        return True

    streamer.send_frame = fake_send  # type: ignore[method-assign]

    f0 = b"\xff\x00\x00\x00\xff\x00"
    f1 = b"\x00\x00\xff\xff\xff\x00"
    await streamer.start_raw_frames_stream(f0 + f1, frames_count=2, fps=30, label="CloudFX")
    assert streamer.state == RT_STATE_RUNNING
    assert streamer.is_streaming is True
    assert streamer.active_preset == "CloudFX"

    await asyncio.sleep(0.12)
    await streamer.stop()
    assert streamer.state == RT_STATE_STOPPED
    assert streamer.is_streaming is False
    assert len(sent_frames) >= 2
    assert sent_frames[0] == f0
    assert sent_frames[1] == f1


@pytest.mark.asyncio
async def test_cloud_download_preview_magic_byte_sniffing() -> None:
    """Verify download_preview() detects .gif, .mp4, and .webp via magic bytes for extensionless octet-stream URLs."""
    gif_bytes = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
    mp4_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00"
    webp_bytes = b"RIFF\x18\x00\x00\x00WEBPVP8 "

    async def handle_gif(request: web.Request) -> web.Response:
        return web.Response(body=gif_bytes, content_type="application/octet-stream")

    async def handle_mp4(request: web.Request) -> web.Response:
        return web.Response(body=mp4_bytes, content_type="application/octet-stream")

    async def handle_webp(request: web.Request) -> web.Response:
        return web.Response(body=webp_bytes, content_type="application/octet-stream")

    app = web.Application()
    app.router.add_get("/blob/1", handle_gif)
    app.router.add_get("/blob/2", handle_mp4)
    app.router.add_get("/blob/3", handle_webp)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    try:
        cloud = TwinklyCloudClient()
        assert await cloud.download_preview(f"http://127.0.0.1:{port}/blob/1") == (gif_bytes, ".gif")
        assert await cloud.download_preview(f"http://127.0.0.1:{port}/blob/2") == (mp4_bytes, ".mp4")
        assert await cloud.download_preview(f"http://127.0.0.1:{port}/blob/3") == (webp_bytes, ".webp")
        await cloud.close()
    finally:
        await runner.cleanup()


def test_extract_preview_urls_prefers_rgb_over_aww() -> None:
    """Verify _extract_preview_urls never picks AWW/MONO when default/RGB/RGBW/imageUrl exists."""
    from custom_components.twinkly_pro.twinkly_client.cloud import (
        _extract_preview_urls,
        _extract_preview_urls_with_profile,
    )

    # 1. Realistic v4 payload where AWW sorts alphabetically before RGB
    item_v4 = {
        "name": "Matrix1",
        "previews": {
            "2d": {
                "AWW": {"animated": "https://cdn.example.com/matrix_aww.gif", "static": "https://cdn.example.com/matrix_aww.jpg"},
                "RGB": {"animated": "https://cdn.example.com/matrix_rgb.gif", "static": "https://cdn.example.com/matrix_rgb.jpg"},
                "RGBW": {"animated": "https://cdn.example.com/matrix_rgbw.gif"},
            },
            "3d": {
                "AWW": {"animated": "https://cdn.example.com/matrix_3d_aww.gif"},
            },
        },
    }
    p_url, v_url, prof = _extract_preview_urls_with_profile(item_v4)
    assert p_url == "https://cdn.example.com/matrix_rgb.gif"
    assert v_url == ""
    assert prof == "RGB"

    # 2. previews["default"] wins before 2d/AWW
    item_default = {
        "name": "RainbowVortex",
        "previews": {
            "default": "https://cdn.example.com/vortex_default.gif",
            "2d": {
                "AWW": {"animated": "https://cdn.example.com/vortex_aww.gif"},
            },
        },
    }
    assert _extract_preview_urls(item_default) == ("https://cdn.example.com/vortex_default.gif", "")

    # 3. Last-resort fallback to AWW only if literally nothing else exists
    item_aww_only = {
        "name": "WarmCandle",
        "previews": {
            "2d": {
                "AWW": {"animated": "https://cdn.example.com/candle_aww.gif"},
            },
        },
    }
    p_aww, v_aww, prof_aww = _extract_preview_urls_with_profile(item_aww_only)
    assert p_aww == "https://cdn.example.com/candle_aww.gif"
    assert v_aww == ""
    assert prof_aww == "AWW"

    # 4. RGBW is preferred over AWW when RGB is absent
    item_rgbw = {
        "name": "Snowfall",
        "previews": {
            "2d": {
                "AWW": {"animated": "https://cdn.example.com/snow_aww.gif"},
                "RGBW": {"animated": "https://cdn.example.com/snow_rgbw.gif"},
            },
        },
    }
    assert _extract_preview_urls(item_rgbw) == ("https://cdn.example.com/snow_rgbw.gif", "")


def test_extract_all_preview_candidates_prefers_2d_rgb_mp4_and_media_content_url() -> None:
    """Verify _extract_all_preview_candidates prioritizes 2d RGB MP4, parses nested default, and keeps backup contentUrl."""
    from custom_components.twinkly_pro.twinkly_client.cloud import (
        _extract_all_preview_candidates,
        _is_twinkly_host,
    )

    # 1. 2d.RGB.mp4 beats previews.default.gif
    item_mp4 = {
        "name": "ChristmasBeams",
        "type": "NATIVE",
        "previews": {
            "default": "https://cdn.example.com/lowres_default.gif",
            "2d": {
                "AWW": {"mp4": "https://cdn.example.com/aww.mp4"},
                "RGB": {
                    "animated": "https://cdn.example.com/hd_2d_rgb.mp4",
                    "gif": "https://cdn.example.com/low_2d_rgb.gif",
                },
            },
        },
    }
    p_u, v_u, prof, cands = _extract_all_preview_candidates(item_mp4)
    assert v_u == "https://cdn.example.com/hd_2d_rgb.mp4"
    assert p_u == "https://cdn.example.com/low_2d_rgb.gif"
    assert prof == "RGB"
    assert cands[0] == "https://cdn.example.com/hd_2d_rgb.mp4"
    assert "https://cdn.example.com/lowres_default.gif" in cands
    assert "https://cdn.example.com/aww.mp4" not in cands

    # 2. Nested previews.default dict skips AWW and extracts RGB URL
    item_nested = {
        "name": "Pacman1",
        "type": "MEDIA",
        "previews": {
            "default": {
                "AWW": {"url": "https://cdn.example.com/pac_aww.gif"},
                "RGB": {"url": "https://cdn.example.com/pac_rgb.mp4"},
            }
        },
        "contentUrl": "https://cdn.ledworks.io/assets/noext-asset-id",
    }
    p_n, v_n, prof_n, cands_n = _extract_all_preview_candidates(item_nested)
    assert v_n == "https://cdn.example.com/pac_rgb.mp4"
    assert p_n == ""
    assert prof_n == "RGB"
    assert "https://cdn.example.com/pac_aww.gif" not in cands_n
    assert "https://cdn.ledworks.io/assets/noext-asset-id" in cands_n

    # 3. _is_twinkly_host recognizes ledworks.io
    assert _is_twinkly_host("https://cdn.ledworks.io/foo") is True
    assert _is_twinkly_host("https://evil.example.com/foo") is False


@pytest.mark.asyncio
async def test_cloud_catalog_enriches_v2_only_effects_via_v4_detail() -> None:
    """Verify /v2-only static effects probe GET /v4/effects/source/{uuid}?fields=meta for HD previews."""
    detail_calls: list[str] = []

    async def handle_v4_all(request: web.Request) -> web.Response:
        return web.json_response({"count": 0, "effects": [], "next_page": None})

    async def handle_v2_all(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "count": 2,
                "effects": [
                    {
                        "uuid": "uuid-batsignal",
                        "name": "Bat-Signal",
                        "type": "MEDIA",
                        "category": "store",
                        "imageUrl": "https://cdn.example.com/bat.jpg",
                        "contentUrl": "https://cdn.example.com/bat-raw",
                    },
                    {
                        "uuid": "uuid-bubbly",
                        "name": "Bubbly",
                        "type": "MEDIA",
                        "category": "store",
                        "imageUrl": "https://cdn.example.com/bubbly.jpg",
                    },
                ],
                "next_page": None,
            }
        )

    async def handle_v4_detail(request: web.Request) -> web.Response:
        uid = request.match_info["uid"]
        detail_calls.append(uid)
        if uid == "uuid-batsignal":
            return web.json_response(
                {
                    "uuid": uid,
                    "previews": {
                        "2d": {
                            "RGB": {"video": "https://cdn.example.com/bat_hd.mp4"}
                        }
                    },
                }
            )
        return web.Response(status=404)

    async def handle_empty(request: web.Request) -> web.Response:
        return web.json_response({})

    app = web.Application()
    app.router.add_get("/v4/effects/source", handle_v4_all)
    app.router.add_get("/v4/effects/source/{uid}", handle_v4_detail)
    app.router.add_get("/v2/effects/source", handle_v2_all)
    app.router.add_get("/v2/users/me", handle_empty)
    app.router.add_get("/v2/devices", handle_empty)
    app.router.add_get("/v2/objects", handle_empty)
    app.router.add_get("/v3/installations", handle_empty)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    import custom_components.twinkly_pro.twinkly_client.cloud as cloud_mod

    old_base = cloud_mod.TWINKLY_CLOUD_BASE
    cloud_mod.TWINKLY_CLOUD_BASE = f"http://127.0.0.1:{port}/v2"
    try:
        cloud = TwinklyCloudClient()
        cloud.set_token("tok-123")
        res = await cloud.fetch_cloud_effects_catalog(verbose_log=False)
        by_uuid = {e["cloud_uuid"]: e for e in res["cloud_effects"]}
        assert "uuid-batsignal" in detail_calls
        assert "uuid-bubbly" in detail_calls
        assert by_uuid["uuid-batsignal"]["video_url"] == "https://cdn.example.com/bat_hd.mp4"
        assert "https://cdn.example.com/bat-raw" in by_uuid["uuid-batsignal"]["preview_candidates"]
        assert res["diagnostics"]["v4_detail_probed"] == 2
        assert res["diagnostics"]["v4_detail_enriched"] == 1
        assert "previews_shape" in res["diagnostics"]["static_or_missing_sample"][0]
        await cloud.close()
    finally:
        cloud_mod.TWINKLY_CLOUD_BASE = old_base
        await runner.cleanup()


@pytest.mark.asyncio
async def test_cloud_compile_omits_null_geometry_and_retries_rgbw_as_rgb() -> None:
    """Verify compile_cloud_effect omits null geometry and retries RGBW->RGB on HTTP 400 expanding to [W=0,R,G,B]."""
    seen_payloads: list[dict[str, Any]] = []
    rgb_frame = bytes([10, 20, 30, 200, 150, 100])  # 2 RGB LEDs

    async def handle_build(request: web.Request) -> web.Response:
        body = await request.json()
        seen_payloads.append(body)
        if body["ledProfile"] == "RGBW":
            return web.Response(status=400, text="RGBW unsupported")
        return web.json_response(
            {
                "compiledEffect": {
                    "id": "comp-rgb",
                    "frameSize": 6,
                    "framesCount": 1,
                    "fps": 15,
                }
            }
        )

    async def handle_bin(request: web.Request) -> web.Response:
        return web.Response(body=(b"\x00" * 46) + rgb_frame, content_type="application/octet-stream")

    app = web.Application()
    app.router.add_post("/v3/effects/build/inline", handle_build)
    app.router.add_get("/v3/effects/compiled/inline/comp-rgb/binary", handle_bin)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    import custom_components.twinkly_pro.twinkly_client.cloud as cloud_mod

    old_base = cloud_mod.TWINKLY_CLOUD_BASE
    cloud_mod.TWINKLY_CLOUD_BASE = f"http://127.0.0.1:{port}/v2"
    try:
        cloud = TwinklyCloudClient()
        cloud.set_token("tok-123")
        raw, fc, out_fps, cid = await cloud.compile_cloud_effect(
            source_uuid="u-rgb-only",
            coordinates=[LedCoordinate(x=0.0, y=0.0, z=0.0), LedCoordinate(x=1.0, y=1.0, z=0.0)],
            led_profile="RGBW",
            fps=15,
            geometry=None,
        )
        assert len(seen_payloads) == 2
        assert "geometry" not in seen_payloads[0]["layout"]
        assert seen_payloads[0]["ledProfile"] == "RGBW"
        assert seen_payloads[1]["ledProfile"] == "RGB"
        assert fc == 1 and out_fps == 15 and cid == "comp-rgb"
        # Expanded to [W=0, R, G, B]
        assert raw == bytes([0, 10, 20, 30, 0, 200, 150, 100])
        await cloud.close()
    finally:
        cloud_mod.TWINKLY_CLOUD_BASE = old_base
        await runner.cleanup()


def test_encode_rgb_frames_to_gif_and_virtual_coords() -> None:
    """Verify virtual 2D square coords and pure-Python multi-frame GIF89a encoding."""
    import struct
    from custom_components.twinkly_pro.twinkly_client import (
        encode_rgb_frames_to_gif,
        make_virtual_2d_square_coords,
    )

    coords = make_virtual_2d_square_coords(8)
    assert len(coords) == 64
    assert coords[0].x == pytest.approx(-1.0) and coords[0].y == pytest.approx(1.0)
    assert coords[-1].x == pytest.approx(1.0) and coords[-1].y == pytest.approx(-1.0)

    # Build 2 frames of 4x4 RGB (frame 0 = red/blue stripes, frame 1 = green/white)
    f0 = bytes([255, 0, 0, 0, 0, 255] * 8)
    f1 = bytes([0, 255, 0, 255, 255, 255] * 8)
    gif = encode_rgb_frames_to_gif(f0 + f1, 4, 4, 2, fps=10, upscale_to=8)
    assert gif[:6] == b"GIF89a"
    w, h = struct.unpack("<HH", gif[6:10])
    assert (w, h) == (8, 8)
    assert b"NETSCAPE2.0" in gif
    assert gif[-1] == 0x3B
    assert len(gif) > 800


def test_official_music_moods_drivers_and_extended_layouts() -> None:
    """Verify official 6 moods, 26 driver UUIDs, and extended SKU layout fallbacks."""
    from custom_components.twinkly_pro.twinkly_client import (
        DeviceLayout,
        KNOWN_MUSIC_DRIVER_NAMES,
        KNOWN_MUSIC_MOODS,
        KNOWN_MUSIC_MOOD_COLORS,
    )

    assert len(KNOWN_MUSIC_MOODS) == 6
    assert KNOWN_MUSIC_MOODS[3] == ("Fluo", "🔋")
    assert KNOWN_MUSIC_MOODS[4] == ("Chillout", "🍸")
    assert KNOWN_MUSIC_MOODS[5] == ("Pop", "🎸")
    assert set(KNOWN_MUSIC_MOOD_COLORS.keys()) == set(KNOWN_MUSIC_MOODS.keys())
    assert len(KNOWN_MUSIC_DRIVER_NAMES) == 26
    assert KNOWN_MUSIC_DRIVER_NAMES["00000000-0000-0000-0000-000000000001"] == "VU meter"
    assert KNOWN_MUSIC_DRIVER_NAMES["00000000-0000-0000-0000-000001000009"] == "Red Line"

    for sku, count, expected_src in (
        ("TWW400", 400, "2d"),
        ("TWN260", 260, "2d"),
        ("TI200", 200, "2d"),
        ("DAL050", 50, "2d"),
        ("NE100", 100, "2d"),
    ):
        coords, src = DeviceLayout.create_default_coordinates(count, product_code=sku)
        assert len(coords) == count
        assert src == expected_src


@pytest.mark.asyncio
async def test_cloud_v4_refresh_preview_favorite_and_bundles() -> None:
    """Verify token refresh, dedicated preview endpoint, favorites, store unwrap, bundles & v3 scenes."""
    gif_bytes = b"GIF89a\x02\x00\x02\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff\x2c\x00\x00\x00\x00\x02\x00\x02\x00\x00\x02\x02\x84\x51\x00\x3b"
    calls: dict[str, Any] = {"favorite": None, "associated": False, "refreshed": False}

    async def handle_refresh(request: web.Request) -> web.Response:
        body = await request.json()
        assert body["refreshToken"] == "rt-old"
        calls["refreshed"] = True
        return web.json_response({"access_token": "tok-new", "refreshToken": "rt-new"})

    async def handle_preview(request: web.Request) -> web.Response:
        uid = request.match_info["uid"]
        if uid == "u-bin":
            return web.Response(body=gif_bytes, content_type="image/gif")
        if uid == "u-json":
            return web.json_response({"animated": "https://cdn.example.com/u_json.mp4"})
        return web.Response(status=404)

    async def handle_user_attr(request: web.Request) -> web.Response:
        if request.method == "PUT":
            calls["favorite"] = await request.json()
            return web.json_response({"ok": True})
        if request.method == "POST":
            calls["associated"] = True
            return web.json_response({"ok": True}, status=201)
        return web.Response(status=405)

    async def handle_v4_source(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "count": 1,
                "effects": [
                    {
                        "uuid": "u-custom-fav",
                        "name": "My Fav",
                        "type": "NATIVE",
                        "category": "custom",
                        "userAttributes": {"preferred": True},
                        "previews": {"2d": {"RGB": {"mp4": "https://cdn.example.com/fav.mp4"}}},
                    }
                ],
                "next_page": None,
            }
        )

    async def handle_store(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "storeEffects": [
                    {
                        "owned": True,
                        "bundleOrder": 1,
                        "effect": {
                            "uuid": "u-store-1",
                            "name": "Aurora Store",
                            "type": "MEDIA",
                            "tags": ["Winter"],
                            "previews": {"2d": {"RGB": {"mp4": "https://cdn.example.com/store1.mp4"}}},
                        },
                    }
                ]
            }
        )

    async def handle_shared_top(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "effects": [
                    {
                        "uuid": "u-shared-1",
                        "name": "Community Burst",
                        "type": "MEDIA",
                        "previews": {"2d": {"RGB": {"mp4": "https://cdn.example.com/shared1.mp4"}}},
                    }
                ]
            }
        )

    async def handle_bundles(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "bundles": [
                    {
                        "id": "b-winter",
                        "name": "Winter Pack",
                        "description": "Official winter bundle",
                        "order": 1,
                        "themeColor": "#1d4ed8",
                        "tags": ["Winter"],
                    }
                ]
            }
        )

    async def handle_bundle_detail(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "id": "b-winter",
                "effects": ["u-store-1", "u-shared-1"],
            }
        )

    async def handle_installations(request: web.Request) -> web.Response:
        return web.json_response({"installations": [{"id": "inst-1", "name": "Home", "scenes": []}]})

    async def handle_inst_scenes(request: web.Request) -> web.Response:
        return web.json_response({"scenes": [{"id": "sc-1", "name": "Movie Night"}]})

    async def handle_empty(request: web.Request) -> web.Response:
        return web.json_response({})

    app = web.Application()
    app.router.add_post("/v2/auth/refresh", handle_refresh)
    app.router.add_get("/v4/effects/source/preview/{uid}", handle_preview)
    app.router.add_put("/v4/effects/source/{uid}/user", handle_user_attr)
    app.router.add_post("/v4/effects/source/{uid}/user", handle_user_attr)
    app.router.add_get("/v4/effects/source", handle_v4_source)
    app.router.add_get("/v4/effects/source/store", handle_store)
    app.router.add_get("/v4/effects/source/shared/top", handle_shared_top)
    app.router.add_get("/v4/effects/bundles", handle_bundles)
    app.router.add_get("/v4/effects/bundles/{bid}", handle_bundle_detail)
    app.router.add_get("/v2/effects/source", handle_empty)
    app.router.add_get("/v2/users/me", handle_empty)
    app.router.add_get("/v2/devices", handle_empty)
    app.router.add_get("/v2/objects", handle_empty)
    app.router.add_get("/v3/installations", handle_installations)
    app.router.add_get("/v3/installations/{iid}/scenes", handle_inst_scenes)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    import custom_components.twinkly_pro.twinkly_client.cloud as cloud_mod

    old_base = cloud_mod.TWINKLY_CLOUD_BASE
    cloud_mod.TWINKLY_CLOUD_BASE = f"http://127.0.0.1:{port}/v2"
    try:
        cloud = TwinklyCloudClient()
        cloud.set_token("tok-old")
        cloud.set_refresh_token("rt-old")

        # 1. Token refresh
        assert await cloud.refresh_access_token() is True
        assert calls["refreshed"] is True
        assert cloud.token == "tok-new"
        assert cloud.refresh_token == "rt-new"

        # 2. Dedicated preview endpoint (direct binary + JSON URL)
        b_data, b_ext, b_err, b_urls = await cloud.fetch_effect_preview("u-bin")
        assert b_data == gif_bytes and b_ext == ".gif" and b_err == "" and b_urls == []
        j_data, j_ext, j_err, j_urls = await cloud.fetch_effect_preview("u-json")
        assert j_data is None and j_ext == "" and j_urls == ["https://cdn.example.com/u_json.mp4"]

        # 3. Two-way favorite + store associate
        assert await cloud.set_effect_favorite("u-store-1", True) is True
        assert calls["favorite"] == {"preferred": True}
        assert await cloud.associate_store_effect("u-store-1") is True
        assert calls["associated"] is True

        # 4. Full catalog: store unwrap, shared/top tag, official bundles, preferred favorite & v3 scenes
        res = await cloud.fetch_cloud_effects_catalog(verbose_log=False)
        by_uuid = {e["cloud_uuid"]: e for e in res["cloud_effects"]}
        assert by_uuid["u-custom-fav"]["cloud_favorite"] is True
        assert by_uuid["u-store-1"]["name"] == "Aurora Store"
        assert "Community" in by_uuid["u-shared-1"]["tags"]
        assert res["diagnostics"]["found_official_bundles"] == 1
        bundle_pack = next(p for p in res["cloud_packs"] if p["id"] == "cloud_bundle_b-winter")
        assert bundle_pack["official_bundle"] is True
        assert bundle_pack["effect_ids"] == ["cloud_u-store-1", "cloud_u-shared-1"]
        assert any(sc["name"] == "Movie Night" for sc in res["cloud_scenes"])

        await cloud.close()
    finally:
        cloud_mod.TWINKLY_CLOUD_BASE = old_base
        await runner.cleanup()









