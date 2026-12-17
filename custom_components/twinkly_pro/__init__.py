"""The Twinkly Pro integration for Home Assistant."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any
import uuid

from .const import (
    BUILTIN_EFFECT_PRESETS,
    CONF_DEVICES,
    CONF_HOST,
    CONF_MAC,
    DOMAIN,
    PANEL_ICON,
    PANEL_STATIC_PATH,
    PANEL_TITLE,
    PANEL_URL_PATH,
    SERVICE_CONFIGURE_SYNC_GROUP,
    SERVICE_SET_MODE,
    SERVICE_SET_PLAYLIST,
    SERVICE_START_RT_EFFECT,
    SERVICE_STOP_RT_EFFECT,
    SERVICE_UPLOAD_GENERATED_MOVIE,
)
from .twinkly_client import (
    CURATED_GALLERY_TEMPLATES,
    MAX_DURATION,
    MAX_FPS,
    MIN_DURATION,
    MIN_FPS,
    SyncInfo,
    validate_effect_params,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant, ServiceCall
    from .coordinator import TwinklyProCoordinator
    from .twinkly_client import DeviceCapabilities

try:
    import voluptuous as vol
    from homeassistant.components import panel_custom, websocket_api
    from homeassistant.components.http import StaticPathConfig
    from homeassistant.const import Platform

    PLATFORMS: list[Platform] = [
        Platform.LIGHT,
        Platform.SELECT,
        Platform.NUMBER,
        Platform.BUTTON,
        Platform.SENSOR,
    ]
    _HAS_HA = True
except ImportError:
    # Allows standalone unit testing of custom_components.twinkly_pro.twinkly_client
    # without requiring the full Home Assistant core runtime installed.
    PLATFORMS = []
    _HAS_HA = False

_LOGGER = logging.getLogger(__name__)


def _async_cleanup_unsupported_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    caps: DeviceCapabilities,
    mac_prefix: str = "",
) -> None:
    """Remove entities from HA entity registry that are unsupported by DeviceCapabilities."""
    from homeassistant.helpers import entity_registry as er

    ent_reg = er.async_get(hass)
    is_music = caps.device_category == "music_dongle"

    supported_suffixes: set[str] = set()
    if caps.supports_light:
        supported_suffixes.update({"_light", "_operating_mode"})
    if caps.supports_multi_movies:
        supported_suffixes.add("_active_movie")
    if caps.supports_playlists:
        supported_suffixes.add("_playlist_track")
    if caps.supports_music_reactive:
        supported_suffixes.add("_music_driver")
    if caps.supports_rt_streaming:
        supported_suffixes.add("_live_rt_preset")

    if is_music:
        supported_suffixes.update(
            {
                "_mic_sensitivity",
                "_next_music_preset",
                "_prev_music_preset",
                "_music_dongle_status",
            }
        )
    else:
        if caps.supports_light and caps.supports_brightness:
            supported_suffixes.add("_brightness_pct")
        if caps.supports_playlists or caps.supports_multi_movies:
            supported_suffixes.update({"_next_effect", "_prev_effect"})
        if caps.supports_sync_group:
            supported_suffixes.update({"_leave_sync_group", "_sync_group_role"})
        if caps.supports_multi_movies:
            supported_suffixes.add("_flash_memory_used")
        if caps.supports_light:
            supported_suffixes.add("_led_count")
        if caps.is_matrix_tiles:
            supported_suffixes.add("_matrix_tiles")

    all_known_suffixes = (
        "_light",
        "_operating_mode",
        "_active_movie",
        "_playlist_track",
        "_music_driver",
        "_live_rt_preset",
        "_mic_sensitivity",
        "_brightness_pct",
        "_next_music_preset",
        "_prev_music_preset",
        "_next_effect",
        "_prev_effect",
        "_leave_sync_group",
        "_music_dongle_status",
        "_sync_group_role",
        "_flash_memory_used",
        "_led_count",
        "_matrix_tiles",
    )

    prefix_lower = f"{mac_prefix.lower()}_" if mac_prefix else ""
    for reg_entry in list(er.async_entries_for_config_entry(ent_reg, entry.entry_id)):
        uid = reg_entry.unique_id
        if prefix_lower and not uid.lower().startswith(prefix_lower):
            continue
        if any(uid.endswith(s) for s in all_known_suffixes) and not any(
            uid.endswith(s) for s in supported_suffixes
        ):
            ent_reg.async_remove(reg_entry.entity_id)


def _sync_active_coordinators(
    hass: HomeAssistant,
) -> dict[str, TwinklyProCoordinator]:
    """Rebuild hass.data[DOMAIN]['coordinators'] strictly from active ConfigEntries, purging any stale/orphaned devices."""
    domain_data = hass.data.setdefault(
        DOMAIN,
        {
            "coordinators": {},
            "entry_coordinators": {},
            "forwarded_entries": set(),
            "panel_registered": False,
            "ws_registered": False,
        },
    )
    entry_coordinators: dict[str, list[TwinklyProCoordinator]] = (
        domain_data.setdefault("entry_coordinators", {})
    )
    old_coordinators: dict[str, TwinklyProCoordinator] = domain_data.get(
        "coordinators", {}
    )

    active_entries = hass.config_entries.async_entries(DOMAIN)
    active_entry_ids = {e.entry_id for e in active_entries}

    # 1. Remove any entry_coordinators belonging to deleted/unloaded ConfigEntries
    for eid in list(entry_coordinators.keys()):
        if eid not in active_entry_ids:
            stale_list = entry_coordinators.pop(eid, [])
            for c in stale_list:
                hass.async_create_task(c.async_shutdown())

    # 2. Order active entries so multi-device entries take priority over redundant single-device entries
    ordered_entries = sorted(
        active_entries,
        key=lambda e: (
            0
            if isinstance(e.data.get(CONF_DEVICES), list)
            and len(e.data[CONF_DEVICES]) > 1
            else 1
        ),
    )

    fresh_coordinators: dict[str, TwinklyProCoordinator] = {}
    active_coord_objs: set[int] = set()
    for entry in ordered_entries:
        for coord in entry_coordinators.get(entry.entry_id, []):
            if coord.coord_id not in fresh_coordinators:
                fresh_coordinators[coord.coord_id] = coord
                active_coord_objs.add(id(coord))

    # 3. Shut down any orphaned coordinator objects left over from older versions (e.g. Curtain-Left / Curtain-Right)
    for old_coord in old_coordinators.values():
        if id(old_coord) not in active_coord_objs:
            hass.async_create_task(old_coord.async_shutdown())

    domain_data["coordinators"] = fresh_coordinators
    return fresh_coordinators


def _resolve_coordinator(
    hass: HomeAssistant, entry_id: str | None = None
) -> TwinklyProCoordinator | None:
    """Find a target TwinklyProCoordinator by coord_id/entry_id or return the first available."""
    coordinators = _sync_active_coordinators(hass)
    if not coordinators:
        return None
    if entry_id:
        if entry_id in coordinators:
            return coordinators[entry_id]
        entry_list = (
            hass.data.get(DOMAIN, {}).get("entry_coordinators", {}).get(entry_id)
        )
        if entry_list:
            return entry_list[0]
    return next(iter(coordinators.values()))


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the Twinkly Pro integration domain."""
    hass.data.setdefault(
        DOMAIN,
        {
            "coordinators": {},
            "entry_coordinators": {},
            "forwarded_entries": set(),
            "panel_registered": False,
            "ws_registered": False,
        },
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Twinkly Pro from a config entry (supports single or multi-device entries)."""
    from homeassistant.helpers import device_registry as dr
    from .coordinator import TwinklyProCoordinator

    hass.data.setdefault(
        DOMAIN,
        {
            "coordinators": {},
            "entry_coordinators": {},
            "forwarded_entries": set(),
            "panel_registered": False,
            "ws_registered": False,
        },
    )
    hass.data[DOMAIN].setdefault("entry_coordinators", {})
    forwarded_entries: set[str] = hass.data[DOMAIN].setdefault(
        "forwarded_entries", set()
    )

    all_entries = hass.config_entries.async_entries(DOMAIN)
    raw_devices = entry.data.get(CONF_DEVICES)
    is_multi_entry = isinstance(raw_devices, list) and len(raw_devices) > 1

    # Check if this is a redundant single-device entry whose MAC is already inside a multi-device entry
    if not is_multi_entry:
        single_mac = str(
            entry.data.get(CONF_MAC)
            or (
                raw_devices[0].get(CONF_MAC)
                if isinstance(raw_devices, list) and raw_devices
                else ""
            )
            or entry.unique_id
            or ""
        ).lower()
        single_host = str(entry.data.get(CONF_HOST, "")).strip()
        for other in all_entries:
            if other.entry_id == entry.entry_id:
                continue
            other_devs = other.data.get(CONF_DEVICES)
            if isinstance(other_devs, list) and len(other_devs) > 1:
                other_macs = {
                    str(d.get(CONF_MAC, "")).lower()
                    for d in other_devs
                    if isinstance(d, dict) and d.get(CONF_MAC)
                }
                if single_mac and single_mac in other_macs:
                    # Propagate IP if needed and auto-remove the duplicate single-device entry
                    if single_host:
                        for c in (
                            hass.data[DOMAIN]
                            .get("entry_coordinators", {})
                            .get(other.entry_id, [])
                        ):
                            if c.coord_id.lower() == single_mac:
                                c.update_host(single_host)
                                hass.async_create_task(c.async_request_refresh())
                    hass.async_create_task(
                        hass.config_entries.async_remove(entry.entry_id)
                    )
                    return True

    device_configs: list[dict[str, Any]]
    if isinstance(raw_devices, list) and raw_devices:
        device_configs = [dict(d) for d in raw_devices if isinstance(d, dict)]
    else:
        device_configs = [dict(entry.data)]

    # If this is a multi-device entry, also schedule removal of any existing duplicate single-device entries
    if is_multi_entry:
        multi_macs = {
            str(d.get(CONF_MAC, "")).lower()
            for d in device_configs
            if d.get(CONF_MAC)
        }
        for other in all_entries:
            if other.entry_id == entry.entry_id:
                continue
            other_devs = other.data.get(CONF_DEVICES)
            if not isinstance(other_devs, list) or len(other_devs) <= 1:
                other_mac = str(
                    other.data.get(CONF_MAC)
                    or (
                        other_devs[0].get(CONF_MAC)
                        if isinstance(other_devs, list) and other_devs
                        else ""
                    )
                    or other.unique_id
                    or ""
                ).lower()
                if other_mac and other_mac in multi_macs:
                    other_host = str(other.data.get(CONF_HOST, "")).strip()
                    if other_host:
                        for d in device_configs:
                            if (
                                str(d.get(CONF_MAC, "")).lower() == other_mac
                                and not d.get(CONF_HOST)
                            ):
                                d[CONF_HOST] = other_host
                    hass.async_create_task(
                        hass.config_entries.async_remove(other.entry_id)
                    )

    entry_coords: list[TwinklyProCoordinator] = []
    for idx, dev_cfg in enumerate(device_configs):
        host = str(dev_cfg.get(CONF_HOST, ""))
        mac = str(dev_cfg.get(CONF_MAC, "")).lower()
        coord_id = mac or f"{entry.entry_id}_{idx}"
        coord = TwinklyProCoordinator(
            hass,
            entry,
            host=host,
            device_config=dev_cfg,
            coord_id=coord_id,
        )
        entry_coords.append(coord)

    await asyncio.gather(
        *(c.async_config_entry_first_refresh() for c in entry_coords)
    )

    hass.data[DOMAIN]["entry_coordinators"][entry.entry_id] = entry_coords
    _sync_active_coordinators(hass)

    # Clean up any stale devices or unsupported entities in HA registries for this entry
    dev_reg = dr.async_get(hass)
    valid_macs = {c.coord_id.lower() for c in entry_coords}
    for dev_entry in list(dr.async_entries_for_config_entry(dev_reg, entry.entry_id)):
        dev_macs = {
            ident[1].lower()
            for ident in dev_entry.identifiers
            if ident[0] == DOMAIN
        }
        if dev_macs and not (dev_macs & valid_macs):
            dev_reg.async_remove_device(dev_entry.id)

    for c in entry_coords:
        mac_prefix = (
            c.data.gestalt.mac
            if c.data and c.data.gestalt.mac
            else str(c.device_config.get(CONF_MAC, c.host))
        )
        _async_cleanup_unsupported_entities(
            hass, entry, c.capabilities, mac_prefix=mac_prefix
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    forwarded_entries.add(entry.entry_id)

    # Register services, WebSocket API, and Twinkly Studio web panel once
    _async_register_services(hass)
    _async_register_websocket_api(hass)
    await _async_register_studio_panel(hass)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Twinkly Pro config entry."""
    domain_data = hass.data.get(DOMAIN, {})
    forwarded_entries: set[str] = domain_data.get("forwarded_entries", set())
    if entry.entry_id in forwarded_entries:
        unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        if unload_ok:
            forwarded_entries.discard(entry.entry_id)
    else:
        unload_ok = True

    if unload_ok:
        entry_coords: list[TwinklyProCoordinator] = domain_data.get(
            "entry_coordinators", {}
        ).pop(entry.entry_id, [])
        coordinators: dict[str, TwinklyProCoordinator] = domain_data.get(
            "coordinators", {}
        )
        coordinators.pop(entry.entry_id, None)
        for c in entry_coords:
            coordinators.pop(c.coord_id, None)
            await c.async_shutdown()
        _sync_active_coordinators(hass)

        remaining = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != entry.entry_id
        ]
        if not remaining:
            for svc in (
                SERVICE_SET_MODE,
                SERVICE_UPLOAD_GENERATED_MOVIE,
                SERVICE_SET_PLAYLIST,
                SERVICE_START_RT_EFFECT,
                SERVICE_STOP_RT_EFFECT,
                SERVICE_CONFIGURE_SYNC_GROUP,
            ):
                if hass.services.has_service(DOMAIN, svc):
                    hass.services.async_remove(DOMAIN, svc)

    return unload_ok


# -----------------------------------------------------------------------------
# Custom Services
# -----------------------------------------------------------------------------


def _async_register_services(hass: HomeAssistant) -> None:
    """Register Twinkly Pro domain services."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_MODE):
        return

    async def handle_set_mode(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get("entry_id"))
        if coord:
            await coord.async_set_mode(str(call.data["mode"]))

    async def handle_upload_generated_movie(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get("entry_id"))
        if not coord:
            return
        params = validate_effect_params(
            {
                "primary_color": call.data.get("primary_color", "#ff007f"),
                "secondary_color": call.data.get("secondary_color", "#00e5ff"),
                "tertiary_color": call.data.get("tertiary_color", "#7c00ff"),
                "speed": call.data.get("speed", 1.0),
                "scale": call.data.get("scale", 1.0),
            }
        )
        await coord.async_upload_generated_movie(
            name=str(call.data.get("name", "Studio Effect"))[:32],
            preset=str(call.data.get("preset", "rainbow_wave")),
            duration_seconds=float(call.data.get("duration_seconds", 6.0)),
            fps=int(call.data.get("fps", 20)),
            params=params,
            activate=True,
        )

    async def handle_set_playlist(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get("entry_id"))
        if not coord:
            return
        target = coord.get_target_coordinator(strict=True)
        entries = list(call.data.get("entries", []))
        async with target._cmd_lock:
            await target.client.set_playlist(entries, activate=True)
            target._force_catalog_refresh = True
        await target.async_request_refresh()

    async def handle_start_rt_effect(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get("entry_id"))
        if not coord:
            return
        params = validate_effect_params(
            {
                "primary_color": call.data.get("primary_color", "#ff007f"),
                "secondary_color": call.data.get("secondary_color", "#00e5ff"),
                "speed": call.data.get("speed", 1.0),
                "scale": call.data.get("scale", 1.0),
            }
        )
        await coord.async_start_rt_effect(
            preset=str(call.data.get("preset", "rainbow_wave")),
            fps=int(call.data.get("fps", 25)),
            params=params,
        )

    async def handle_stop_rt_effect(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get("entry_id"))
        if coord:
            await coord.async_stop_rt_effect()

    async def handle_configure_sync_group(call: ServiceCall) -> None:
        master_id = str(call.data["master_entry_id"])
        slave_ids = [str(x) for x in call.data.get("slave_entry_ids", [])]
        await _async_configure_group_internal(hass, master_id, slave_ids)

    hass.services.async_register(DOMAIN, SERVICE_SET_MODE, handle_set_mode)
    hass.services.async_register(
        DOMAIN, SERVICE_UPLOAD_GENERATED_MOVIE, handle_upload_generated_movie
    )
    hass.services.async_register(DOMAIN, SERVICE_SET_PLAYLIST, handle_set_playlist)
    hass.services.async_register(
        DOMAIN, SERVICE_START_RT_EFFECT, handle_start_rt_effect
    )
    hass.services.async_register(DOMAIN, SERVICE_STOP_RT_EFFECT, handle_stop_rt_effect)
    hass.services.async_register(
        DOMAIN, SERVICE_CONFIGURE_SYNC_GROUP, handle_configure_sync_group
    )


async def _rollback_sync_states(
    modified: list[tuple[TwinklyProCoordinator, SyncInfo]],
) -> None:
    """Best-effort rollback of controller sync states in reverse order on group setup failure."""
    for coord, prev_sync in reversed(modified):
        try:
            async with coord._cmd_lock:
                await coord.client.set_sync(
                    mode=prev_sync.mode or "none",
                    group_uid=prev_sync.group_uid,
                    master_uid=prev_sync.master_uid,
                    slave_id=prev_sync.slave_id,
                    compat_mode=prev_sync.compat_mode,
                )
        except Exception as err:
            _LOGGER.warning(
                "Rollback of sync state failed for %s (%s): %s",
                coord.coord_id,
                coord.host,
                err,
            )


async def _async_configure_group_internal(
    hass: HomeAssistant,
    master_entry_id: str,
    slave_entry_ids: list[str],
) -> dict[str, Any]:
    """Atomically configure Master/Slave group synchronization across selected controllers."""
    coordinators = _sync_active_coordinators(hass)
    master_coord = coordinators.get(master_entry_id)
    if not master_coord:
        raise ValueError(f"Master entry_id '{master_entry_id}' not found")
    if master_coord.is_music_dongle:
        raise ValueError("Twinkly Music dongle cannot act as Master controller")
    if not master_coord.host or not (master_coord.data and master_coord.data.online):
        raise ValueError("Master controller must be online before configuring sync group")

    # Deduplicate and validate all slaves up-front before touching any device
    unique_slaves: list[TwinklyProCoordinator] = []
    seen_ids: set[str] = set()
    for sid in slave_entry_ids:
        if sid in seen_ids:
            continue
        if sid == master_entry_id:
            raise ValueError("Master controller cannot also be added as a Slave")
        seen_ids.add(sid)
        slave_coord = coordinators.get(sid)
        if not slave_coord:
            raise ValueError(f"Slave entry_id '{sid}' not found")
        if slave_coord.is_music_dongle:
            raise ValueError("Twinkly Music dongle cannot be added to a LED sync group")
        if not slave_coord.host or not (slave_coord.data and slave_coord.data.online):
            raise ValueError(
                f"Slave controller '{slave_coord.coord_id}' must be online before grouping"
            )
        unique_slaves.append(slave_coord)

    if not unique_slaves:
        # Disband group on master and any currently attached slaves
        targets_to_disband: list[TwinklyProCoordinator] = [master_coord]
        master_group_uid = master_coord.data.sync.group_uid if master_coord.data else ""
        master_uuid = master_coord.data.gestalt.uuid if master_coord.data else ""
        for coord in coordinators.values():
            if coord is master_coord or coord.is_music_dongle or not coord.data or not coord.data.online:
                continue
            if (
                (master_group_uid and coord.data.sync.group_uid == master_group_uid)
                or (master_uuid and coord.data.sync.master_uid == master_uuid)
            ):
                targets_to_disband.append(coord)

        modified: list[tuple[TwinklyProCoordinator, SyncInfo]] = []
        try:
            for coord in targets_to_disband:
                prev_sync = coord.data.sync if coord.data else SyncInfo()
                async with coord._cmd_lock:
                    await coord.client.set_sync(mode="none")
                modified.append((coord, prev_sync))
        except Exception:
            await _rollback_sync_states(modified)
            raise

        await asyncio.gather(*(c.async_request_refresh() for c in targets_to_disband))
        return {"group_uid": "", "mode": "none"}

    # Two-phase creation: snapshot prior states -> apply Master & Slaves -> rollback on any error
    group_uid = uuid.uuid4().hex[:16]
    master_gestalt = await master_coord.client.get_gestalt()
    master_uuid = master_gestalt.uuid

    modified_states: list[tuple[TwinklyProCoordinator, SyncInfo]] = []
    try:
        prev_master = master_coord.data.sync if master_coord.data else SyncInfo()
        async with master_coord._cmd_lock:
            await master_coord.client.set_sync(mode="master", group_uid=group_uid)
        modified_states.append((master_coord, prev_master))

        for idx, slave_coord in enumerate(unique_slaves, start=1):
            prev_slave = slave_coord.data.sync if slave_coord.data else SyncInfo()
            async with slave_coord._cmd_lock:
                await slave_coord.client.set_sync(
                    mode="slave",
                    group_uid=group_uid,
                    master_uid=master_uuid,
                    slave_id=idx,
                )
            modified_states.append((slave_coord, prev_slave))
    except Exception:
        await _rollback_sync_states(modified_states)
        raise

    await asyncio.gather(
        master_coord.async_request_refresh(),
        *(s.async_request_refresh() for s in unique_slaves),
    )

    return {"group_uid": group_uid, "mode": "master", "slaves": len(unique_slaves)}


# -----------------------------------------------------------------------------
# Embedded Twinkly Studio Panel & WebSocket API
# -----------------------------------------------------------------------------


async def _async_register_studio_panel(hass: HomeAssistant) -> None:
    """Register static frontend assets and the Twinkly Studio sidebar panel."""
    if hass.data[DOMAIN].get("panel_registered"):
        return

    frontend_dir = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                PANEL_STATIC_PATH,
                str(frontend_dir),
                cache_headers=False,
            )
        ]
    )

    await panel_custom.async_register_panel(
        hass,
        webcomponent_name="twinkly-pro-panel",
        frontend_url_path=PANEL_URL_PATH,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=f"{PANEL_STATIC_PATH}/panel.js",
        embed_iframe=False,
        require_admin=False,
    )
    hass.data[DOMAIN]["panel_registered"] = True


def _serialize_coordinator(
    entry_id: str, coord: TwinklyProCoordinator
) -> dict[str, Any]:
    """Serialize a coordinator's full device snapshot for the Twinkly Studio web panel."""
    snap = coord.data
    if not snap:
        return {
            "entry_id": entry_id,
            "host": coord.host,
            "online": False,
        }
    target = coord.get_target_coordinator()
    return {
        "entry_id": entry_id,
        "host": snap.host,
        "online": snap.online,
        "is_music_dongle": coord.is_music_dongle,
        "name": snap.gestalt.device_name,
        "mac": snap.gestalt.mac,
        "uuid": snap.gestalt.uuid,
        "product_code": snap.gestalt.product_code,
        "fw_version": snap.fw_version,
        "number_of_led": snap.gestalt.number_of_led,
        "led_profile": snap.gestalt.led_profile,
        "bytes_per_led": snap.gestalt.bytes_per_led,
        "mode": snap.mode,
        "brightness": {
            "enabled": snap.brightness.enabled,
            "value": snap.brightness.value,
        },
        "color": {
            "red": snap.color.red,
            "green": snap.color.green,
            "blue": snap.color.blue,
            "white": snap.color.white,
        },
        "sync": {
            "mode": snap.sync.mode,
            "group_uid": snap.sync.group_uid,
            "master_uid": snap.sync.master_uid,
            "slave_id": snap.sync.slave_id,
            "routed_to_master_entry_id": (
                target.coord_id if target is not coord else None
            ),
        },
        "movies": {
            "available_frames": snap.movies.available_frames,
            "max_capacity": snap.movies.max_capacity,
            "max_movies": snap.movies.max_movies,
            "current_movie_id": snap.movies.current_movie_id,
            "items": [
                {
                    "id": m.id,
                    "name": m.name,
                    "unique_id": m.unique_id,
                    "frames_number": m.frames_number,
                    "fps": m.fps,
                }
                for m in snap.movies.movies
            ],
        },
        "playlist": {
            "current_id": snap.playlist.current_id,
            "current_unique_id": snap.playlist.current_unique_id,
            "entries": [
                {
                    "unique_id": e.unique_id,
                    "duration": e.duration,
                    "movie_id": e.movie_id,
                    "name": e.name,
                }
                for e in snap.playlist.entries
            ],
        },
        "music": {
            "enabled": snap.music.enabled,
            "active": snap.music.active,
            "current_driver_id": snap.music.current_driver_id,
            "drivers": [
                {"id": d.id, "unique_id": d.unique_id, "name": d.name}
                for d in snap.music.drivers
            ],
        },
        "layout": {
            "source": snap.layout.source,
            "synthesized": snap.layout.synthesized,
            "coordinates": [c.to_dict() for c in snap.layout.coordinates],
        },
        "is_rt_streaming": snap.is_rt_streaming,
        "active_rt_preset": snap.active_rt_preset,
    }


if _HAS_HA:

    def _async_register_websocket_api(hass: HomeAssistant) -> None:
        """Register WebSocket commands for the Twinkly Studio web panel."""
        if hass.data[DOMAIN].get("ws_registered"):
            return

        websocket_api.async_register_command(hass, ws_get_state)
        websocket_api.async_register_command(hass, ws_control_device)
        websocket_api.async_register_command(hass, ws_apply_effect)
        websocket_api.async_register_command(hass, ws_save_playlist)
        websocket_api.async_register_command(hass, ws_configure_group)
        hass.data[DOMAIN]["ws_registered"] = True

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/get_state",
        }
    )
    @websocket_api.async_response
    async def ws_get_state(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Return full state of all Twinkly Pro devices, presets, and gallery."""
        coordinators = _sync_active_coordinators(hass)
        devices = [
            _serialize_coordinator(entry_id, coord)
            for entry_id, coord in coordinators.items()
        ]
        connection.send_result(
            msg["id"],
            {
                "devices": devices,
                "presets": BUILTIN_EFFECT_PRESETS,
                "gallery": CURATED_GALLERY_TEMPLATES,
            },
        )

    def _require_admin_user(
        connection: websocket_api.ActiveConnection, msg_id: int
    ) -> bool:
        """Verify caller is a Home Assistant administrator for privileged WebSocket operations."""
        user = getattr(connection, "user", None)
        if user is not None and not user.is_admin:
            connection.send_error(
                msg_id, "unauthorized", "Administrator privileges required"
            )
            return False
        return True

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/control_device",
            vol.Required("entry_id"): str,
            vol.Required("action"): str,
            vol.Optional("payload", default={}): dict,
        }
    )
    @websocket_api.async_response
    async def ws_control_device(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Execute quick control actions from the Twinkly Studio web panel."""
        coord = _resolve_coordinator(hass, msg["entry_id"])
        if not coord:
            connection.send_error(msg["id"], "not_found", "Device not found")
            return

        action = msg["action"]
        payload = msg.get("payload", {})
        if action == "delete_all_movies" and not _require_admin_user(
            connection, msg["id"]
        ):
            return

        try:
            if action == "set_mode":
                await coord.async_set_mode(str(payload["mode"]))
            elif action == "set_brightness":
                val = max(0, min(100, int(payload["value"])))
                await coord.async_set_brightness(val)
            elif action == "set_color":
                await coord.async_set_color(
                    red=max(0, min(255, int(payload.get("red", 255)))),
                    green=max(0, min(255, int(payload.get("green", 255)))),
                    blue=max(0, min(255, int(payload.get("blue", 255)))),
                    white=(
                        max(0, min(255, int(payload["white"])))
                        if payload.get("white") is not None
                        else None
                    ),
                )
            elif action == "select_movie":
                await coord.async_select_movie(int(payload["movie_id"]))
            elif action == "select_playlist_item":
                await coord.async_select_playlist_item(int(payload["item_id"]))
            elif action == "select_music_driver":
                await coord.async_select_music_driver(
                    driver_id=int(payload["driver_id"]),
                    unique_id=str(payload.get("unique_id", "")),
                )
            elif action == "delete_all_movies":
                target = coord.get_target_coordinator(strict=True)
                async with target._cmd_lock:
                    if target.streamer.is_streaming:
                        await target.streamer.stop()
                    await target.client.delete_all_movies()
                    target._force_catalog_refresh = True
                await target.async_request_refresh()
            elif action == "refresh":
                coord._force_catalog_refresh = True
                await coord.async_request_refresh()
            else:
                connection.send_error(
                    msg["id"], "invalid_action", f"Unknown action: {action}"
                )
                return

            connection.send_result(
                msg["id"],
                {"device": _serialize_coordinator(coord.coord_id, coord)},
            )
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/control_device")
            connection.send_error(msg["id"], "execution_error", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/apply_effect",
            vol.Required("entry_id"): str,
            vol.Required("target_mode"): vol.In(["rt", "upload"]),
            vol.Required("preset"): vol.In(list(BUILTIN_EFFECT_PRESETS.keys())),
            vol.Optional("name", default="Studio Effect"): vol.All(
                str, vol.Length(min=1, max=32)
            ),
            vol.Optional("fps", default=24): vol.All(
                vol.Coerce(int), vol.Range(min=MIN_FPS, max=MAX_FPS)
            ),
            vol.Optional("duration", default=6.0): vol.All(
                vol.Coerce(float), vol.Range(min=MIN_DURATION, max=MAX_DURATION)
            ),
            vol.Optional("params", default={}): dict,
        }
    )
    @websocket_api.async_response
    async def ws_apply_effect(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Start live UDP RT effect or compile & upload 2D/3D movie to device flash."""
        if msg["target_mode"] == "upload" and not _require_admin_user(
            connection, msg["id"]
        ):
            return

        coord = _resolve_coordinator(hass, msg["entry_id"])
        if not coord:
            connection.send_error(msg["id"], "not_found", "Device not found")
            return

        try:
            clean_params = validate_effect_params(msg.get("params"))
            if msg["target_mode"] == "rt":
                await coord.async_start_rt_effect(
                    preset=msg["preset"],
                    fps=int(msg["fps"]),
                    params=clean_params,
                )
                movie_id = None
            else:
                movie_id = await coord.async_upload_generated_movie(
                    name=msg["name"][:32],
                    preset=msg["preset"],
                    duration_seconds=float(msg["duration"]),
                    fps=int(msg["fps"]),
                    params=clean_params,
                    activate=True,
                )

            connection.send_result(
                msg["id"],
                {
                    "movie_id": movie_id,
                    "device": _serialize_coordinator(coord.coord_id, coord),
                },
            )
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/apply_effect")
            connection.send_error(msg["id"], "execution_error", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/save_playlist",
            vol.Required("entry_id"): str,
            vol.Required("entries"): [
                vol.Schema(
                    {
                        vol.Required("unique_id"): vol.All(str, vol.Length(min=1, max=128)),
                        vol.Optional("duration", default=30): vol.All(
                            vol.Coerce(int), vol.Range(min=1, max=3600)
                        ),
                    },
                    extra=vol.ALLOW_EXTRA,
                )
            ],
            vol.Optional("activate", default=True): bool,
        }
    )
    @websocket_api.async_response
    async def ws_save_playlist(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Save edited playlist queue to the Twinkly controller."""
        if not _require_admin_user(connection, msg["id"]):
            return

        coord = _resolve_coordinator(hass, msg["entry_id"])
        if not coord:
            connection.send_error(msg["id"], "not_found", "Device not found")
            return

        try:
            target = coord.get_target_coordinator(strict=True)
            async with target._cmd_lock:
                if target.streamer.is_streaming:
                    await target.streamer.stop()
                await target.client.set_playlist(
                    entries=msg["entries"],
                    activate=bool(msg.get("activate", True)),
                )
                target._force_catalog_refresh = True
            await target.async_request_refresh()
            connection.send_result(
                msg["id"],
                {"device": _serialize_coordinator(target.coord_id, target)},
            )
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/save_playlist")
            connection.send_error(msg["id"], "execution_error", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/configure_group",
            vol.Required("master_entry_id"): str,
            vol.Optional("slave_entry_ids", default=[]): [str],
        }
    )
    @websocket_api.async_response
    async def ws_configure_group(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Create or disband a Master/Slave synchronization group."""
        if not _require_admin_user(connection, msg["id"]):
            return

        try:
            res = await _async_configure_group_internal(
                hass,
                master_entry_id=str(msg["master_entry_id"]),
                slave_entry_ids=[str(x) for x in msg.get("slave_entry_ids", [])],
            )
            coordinators = _sync_active_coordinators(hass)
            devices = [
                _serialize_coordinator(entry_id, coord)
                for entry_id, coord in coordinators.items()
            ]
            connection.send_result(msg["id"], {"group": res, "devices": devices})
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/configure_group")
            connection.send_error(msg["id"], "execution_error", str(err))
