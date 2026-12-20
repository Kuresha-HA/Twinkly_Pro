"""The Twinkly Pro integration for Home Assistant."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import re
import shutil
import struct
from typing import TYPE_CHECKING, Any
import uuid

from .const import (
    ALL_MODES,
    BUILTIN_EFFECT_PRESETS,
    CONF_CLOUD_EMAIL,
    CONF_DEVICES,
    CONF_ENABLE_PANEL,
    CONF_HOST,
    CONF_MAC,
    DOMAIN,
    MUSIC_PRESET_KEYS,
    PANEL_ICON,
    PANEL_STATIC_PATH,
    PANEL_TITLE,
    PANEL_URL_PATH,
    SERVICE_APPLY_SCENE,
    SERVICE_CONFIGURE_SYNC_GROUP,
    SERVICE_DELETE_ALL_EFFECTS,
    SERVICE_SET_MODE,
    SERVICE_SET_PLAYLIST,
    SERVICE_START_RT_EFFECT,
    SERVICE_STOP_RT_EFFECT,
    SERVICE_SYNC_CLOUD_CATALOG,
    SERVICE_UPLOAD_GENERATED_MOVIE,
    VALID_FIT_MODES,
    VERSION,
)
from .twinkly_client import (
    ALL_GALLERY_TAGS,
    CURATED_EFFECT_PACKS,
    CURATED_GALLERY_TEMPLATES,
    MAX_DURATION,
    MAX_FPS,
    MIN_DURATION,
    MIN_FPS,
    SyncInfo,
    TwinklyCloudAuthError,
    TwinklyCloudClient,
    TwinklyMovieCache,
    compile_2d_grid_movie,
    compute_layout_hash,
    encode_rgb_frames_to_gif,
    make_virtual_2d_square_coords,
    normalize_fit_mode,
    resolve_safe_media_path,
    validate_effect_params,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant, ServiceCall
    from .coordinator import TwinklyProCoordinator
    from .twinkly_client import DeviceCapabilities

try:
    from aiohttp import web
    import voluptuous as vol
    from homeassistant.components import frontend, panel_custom, websocket_api
    from homeassistant.components.http import HomeAssistantView, StaticPathConfig
    from homeassistant.components.http.auth import async_sign_path
    from homeassistant.const import Platform
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    from homeassistant.helpers.event import async_track_time_interval
    from homeassistant.helpers.storage import Store

    PLATFORMS: list[Platform] = [
        Platform.LIGHT,
        Platform.SELECT,
        Platform.NUMBER,
        Platform.BUTTON,
        Platform.SENSOR,
    ]
    _HAS_HA = True
except ImportError:
    PLATFORMS = []
    _HAS_HA = False

_LOGGER = logging.getLogger(__name__)
_STORAGE_VERSION = 1
_STUDIO_STORAGE_KEY = f"{DOMAIN}_studio"
_CLOUD_AUTH_STORAGE_KEY = f"{DOMAIN}_cloud_auth"
_MAX_USER_SCENES = 20
_CLOUD_SYNC_INTERVAL = timedelta(hours=24)
_MEDIA_API_PREFIX = "/api/twinkly_pro/media"
_LEGACY_MEDIA_STATIC_PATH = "/twinkly_pro_media"
_MAX_IMPORT_BYTES = 6 * 1024 * 1024  # 6 MB safety budget for imported GIF/WebP/MP4 previews
_MAX_IMPORT_B64_CHARS = int(_MAX_IMPORT_BYTES * 1.45) + 256
_MAX_GRID_FRAMES = 120
_MAX_GRID_DIM = 64
_MAX_GRID_TOTAL_PIXELS = _MAX_GRID_FRAMES * 48 * 48
_SIGNED_URL_TTL = timedelta(hours=12)
_ALLOWED_MEDIA_MIME_EXT: dict[str, str] = {
    "image/gif": ".gif",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/jpeg": ".jpg",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}


def _default_domain_data() -> dict[str, Any]:
    return {
        "coordinators": {},
        "entry_coordinators": {},
        "forwarded_entries": set(),
        "static_registered": False,
        "media_view_registered": False,
        "panel_registered": False,
        "ws_registered": False,
        "stores_loaded": False,
        "movie_cache": None,
        "studio_store": None,
        "cloud_auth_store": None,
        "studio_data": {
            "favorites": [],
            "custom_effects": [],
            "user_scenes": [],
            "cloud_effects": [],
            "cloud_packs": [],
            "cloud_scenes": [],
            "cloud_tags": [],
            "device_layouts": {},
            "last_cloud_sync": "",
            "cloud_diagnostics": {},
        },
        "cloud_auth": {
            "email": "",
            "token": "",
            "refresh_token": "",
        },
        "cloud_sync_unsub": None,
    }


def _ensure_domain_data(hass: HomeAssistant) -> dict[str, Any]:
    return hass.data.setdefault(DOMAIN, _default_domain_data())


async def _async_ensure_stores_loaded(hass: HomeAssistant) -> dict[str, Any]:
    """Lazily initialize persistent HA Stores and disk-backed movie cache."""
    domain_data = _ensure_domain_data(hass)
    if domain_data.get("stores_loaded"):
        return domain_data

    cache_dir = Path(hass.config.path(".storage", "twinkly_pro_cache"))
    domain_data["movie_cache"] = TwinklyMovieCache(cache_dir)

    studio_store = Store(hass, _STORAGE_VERSION, _STUDIO_STORAGE_KEY)
    auth_store = Store(hass, _STORAGE_VERSION, _CLOUD_AUTH_STORAGE_KEY)
    domain_data["studio_store"] = studio_store
    domain_data["cloud_auth_store"] = auth_store

    loaded_studio = await studio_store.async_load()
    if isinstance(loaded_studio, dict):
        domain_data["studio_data"].update(loaded_studio)

    loaded_auth = await auth_store.async_load()
    if isinstance(loaded_auth, dict):
        domain_data["cloud_auth"]["email"] = str(loaded_auth.get("email") or "")
        domain_data["cloud_auth"]["token"] = str(loaded_auth.get("token") or "")
        domain_data["cloud_auth"]["refresh_token"] = str(loaded_auth.get("refresh_token") or "")

    domain_data["stores_loaded"] = True
    return domain_data


async def _async_save_studio_data(hass: HomeAssistant) -> None:
    domain_data = _ensure_domain_data(hass)
    store = domain_data.get("studio_store")
    if store is not None:
        await store.async_save(domain_data["studio_data"])


async def _async_save_cloud_auth(hass: HomeAssistant) -> None:
    domain_data = _ensure_domain_data(hass)
    store = domain_data.get("cloud_auth_store")
    if store is not None:
        await store.async_save(domain_data["cloud_auth"])


def get_saved_device_layout(hass: HomeAssistant, mac: str) -> Any | None:
    """Return a previously persisted real DeviceLayout for `mac`, or None."""
    from .twinkly_client import DeviceLayout

    clean_mac = str(mac or "").lower().strip()
    if not clean_mac:
        return None
    layouts = (
        hass.data.get(DOMAIN, {})
        .get("studio_data", {})
        .get("device_layouts", {})
    )
    if not isinstance(layouts, dict):
        return None
    saved = layouts.get(clean_mac)
    if not isinstance(saved, dict) or not saved.get("coordinates"):
        return None
    layout = DeviceLayout.from_dict(saved, fallback_led_count=0)
    if not layout.coordinates:
        return None
    layout.synthesized = False
    return layout


async def async_save_device_layout(
    hass: HomeAssistant, mac: str, layout: Any
) -> None:
    """Persist a real (non-synthesized) DeviceLayout keyed by device MAC."""
    clean_mac = str(mac or "").lower().strip()
    if (
        not clean_mac
        or layout is None
        or not getattr(layout, "coordinates", None)
        or getattr(layout, "synthesized", True)
    ):
        return
    domain_data = _ensure_domain_data(hass)
    studio = domain_data["studio_data"]
    layouts = studio.setdefault("device_layouts", {})
    if not isinstance(layouts, dict):
        layouts = {}
        studio["device_layouts"] = layouts

    lh = compute_layout_hash(layout.coordinates)
    existing = layouts.get(clean_mac)
    if isinstance(existing, dict) and existing.get("hash") == lh:
        return

    entry = layout.to_storage_dict()
    entry["synthesized"] = False
    entry["hash"] = lh
    layouts[clean_mac] = entry
    await _async_save_studio_data(hass)


def _build_merged_gallery(domain_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Merge builtin curated templates, synced cloud effects, and user custom effects."""
    studio = domain_data.get("studio_data", {})
    custom_effects = studio.get("custom_effects") or []
    cloud_effects = studio.get("cloud_effects") or []
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in (*custom_effects, *cloud_effects, *CURATED_GALLERY_TEMPLATES):
        if not isinstance(item, dict):
            continue
        eid = str(item.get("id") or "")
        if not eid or eid in seen:
            continue
        seen.add(eid)
        merged.append(item)
    return merged


def _build_merged_packs(domain_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Merge cloud packs and curated built-in packs."""
    studio = domain_data.get("studio_data", {})
    cloud_packs = studio.get("cloud_packs") or []
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pack in (*cloud_packs, *CURATED_EFFECT_PACKS):
        if not isinstance(pack, dict):
            continue
        pid = str(pack.get("id") or "")
        if not pid or pid in seen:
            continue
        seen.add(pid)
        merged.append(pack)
    return merged


def _build_merged_tags(domain_data: dict[str, Any]) -> list[dict[str, str]]:
    """Merge built-in gallery tags with any additional tags discovered from Twinkly Cloud."""
    studio = domain_data.get("studio_data", {})
    merged: list[dict[str, str]] = []
    seen_l: set[str] = set()

    def _add(tag_id: str, label: str = "", icon: str = "🏷") -> None:
        clean = str(tag_id or "").strip()
        if not clean or clean.lower() in seen_l:
            return
        seen_l.add(clean.lower())
        merged.append(
            {
                "id": clean,
                "label": str(label or clean),
                "icon": str(icon or ("✨" if clean.lower() == "custom" else "🏷")),
            }
        )

    for tag in ALL_GALLERY_TAGS:
        _add(tag.get("id", ""), tag.get("label", ""), tag.get("icon", "🏷"))
    for tag in studio.get("cloud_tags") or []:
        if isinstance(tag, dict):
            _add(tag.get("id", ""), tag.get("label", ""), tag.get("icon", "🏷"))
        elif isinstance(tag, str):
            _add(tag)
    for eff in studio.get("cloud_effects") or []:
        if isinstance(eff, dict):
            for tn in eff.get("tags") or []:
                if isinstance(tn, str):
                    _add(tn)
    return merged


_EXT_RANK: dict[str, int] = {
    ".mp4": 5,
    ".webm": 5,
    ".webp": 4,
    ".gif": 3,
    ".png": 1,
    ".jpg": 1,
    ".jpeg": 1,
}


def _inspect_gif_dimensions(data: bytes) -> str:
    """Return 'WxH' dimension string from a GIF87a/89a header, or '' if not a valid GIF."""
    if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        if w > 0 and h > 0:
            return f"{w}x{h}"
    return ""


def _decode_local_image_to_grid(
    file_path: Path, grid_size: int = 32, max_frames: int = 120
) -> tuple[list[list[list[tuple[int, int, int]]]], int] | None:
    """Decode a cached GIF/WebP/PNG/JPG into a 2D RGB grid sequence using Pillow (if installed)."""
    try:
        from PIL import Image, ImageSequence  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        with Image.open(file_path) as im:
            frames: list[list[list[tuple[int, int, int]]]] = []
            delays: list[int] = []
            for idx, frame in enumerate(ImageSequence.Iterator(im)):
                if idx >= max_frames:
                    break
                delays.append(max(20, int(frame.info.get("duration", 66) or 66)))
                rgb = frame.convert("RGB").resize((grid_size, grid_size), Image.Resampling.BILINEAR)
                px = list(rgb.getdata())
                grid: list[list[tuple[int, int, int]]] = []
                for y in range(grid_size):
                    row = px[y * grid_size : (y + 1) * grid_size]
                    grid.append([(int(r), int(g), int(b)) for r, g, b in row])
                frames.append(grid)
            if not frames:
                return None
            avg_ms = sum(delays) / len(delays)
            fps = max(MIN_FPS, min(MAX_FPS, round(1000.0 / max(16.0, avg_ms))))
            return frames, fps
    except Exception:
        return None


def _preview_url_ext(url: str) -> str:
    clean = (url or "").split("?", 1)[0].split("#", 1)[0].lower()
    for ext in _EXT_RANK:
        if clean.endswith(ext):
            return ext
    return ""


async def _async_cache_stats(
    hass: HomeAssistant, movie_cache: TwinklyMovieCache | None
) -> dict[str, Any]:
    """Fetch movie cache stats without blocking the event loop."""
    if movie_cache is None:
        return {}
    return await hass.async_add_executor_job(movie_cache.stats)


def _normalize_media_url(url: str) -> str:
    """Normalize legacy /twinkly_pro_media/ URLs to the authenticated /api/twinkly_pro/media/ view."""
    clean = str(url or "").strip()
    if clean.startswith(f"{_LEGACY_MEDIA_STATIC_PATH}/"):
        return f"{_MEDIA_API_PREFIX}/{clean[len(_LEGACY_MEDIA_STATIC_PATH) + 1:]}"
    return clean


def _sign_media_url(hass: HomeAssistant, connection: Any, url: str) -> str:
    """Sign local /api/twinkly_pro/media/ URLs for the active authenticated WS session."""
    norm = _normalize_media_url(url)
    if not norm.startswith(f"{_MEDIA_API_PREFIX}/"):
        return norm
    clean_path = norm.split("?", 1)[0].split("#", 1)[0]
    if not _HAS_HA:
        return clean_path
    try:
        return async_sign_path(
            hass,
            clean_path,
            _SIGNED_URL_TTL,
            refresh_token_id=getattr(connection, "refresh_token_id", None),
        )
    except Exception:
        return clean_path


def _sign_gallery_for_connection(
    hass: HomeAssistant, connection: Any, gallery: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Return shallow-copied gallery items with signed private media URLs."""
    out: list[dict[str, Any]] = []
    for item in gallery:
        if not isinstance(item, dict):
            continue
        p_url = str(item.get("preview_url") or "")
        v_url = str(item.get("video_url") or "")
        if p_url.startswith((f"{_MEDIA_API_PREFIX}/", f"{_LEGACY_MEDIA_STATIC_PATH}/")) or v_url.startswith(
            (f"{_MEDIA_API_PREFIX}/", f"{_LEGACY_MEDIA_STATIC_PATH}/")
        ):
            copied = dict(item)
            if p_url:
                copied["preview_url"] = _sign_media_url(hass, connection, p_url)
            if v_url:
                copied["video_url"] = _sign_media_url(hass, connection, v_url)
            out.append(copied)
        else:
            out.append(item)
    return out


def _delete_orphan_media_files(media_root: Path, effect_id: str) -> int:
    """Delete any uploaded media files matching a safe custom/media effect_id."""
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(effect_id or ""))
    if not safe_id or safe_id != effect_id:
        return 0
    if not media_root.exists():
        return 0
    removed = 0
    for ext in (*_ALLOWED_MEDIA_MIME_EXT.values(), ".jpeg"):
        candidate = resolve_safe_media_path(media_root, f"{safe_id}{ext}")
        if candidate is not None:
            try:
                candidate.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
    return removed


async def _async_cache_cloud_previews(
    hass: HomeAssistant,
    cloud: TwinklyCloudClient,
    cloud_effects: list[dict[str, Any]],
) -> tuple[int, dict[str, Any]]:
    """Download and cache full-color RGB Twinkly Cloud previews locally into cloud_previews_v2."""
    media_root = Path(hass.config.path(".storage", "twinkly_pro_media"))
    old_preview_dir = media_root / "cloud_previews"
    preview_dir = media_root / "cloud_previews_v2"

    def _prepare_preview_dirs() -> None:
        if old_preview_dir.exists():
            shutil.rmtree(old_preview_dir, ignore_errors=True)
        preview_dir.mkdir(parents=True, exist_ok=True)

    await hass.async_add_executor_job(_prepare_preview_dirs)
    sem = asyncio.Semaphore(12)
    cached_count = 0
    failed_reasons: dict[str, int] = {}
    gif_res_counts: dict[str, int] = {}
    compiled_failed_sample: list[dict[str, str]] = []
    summary: dict[str, Any] = {
        "cached_gif": 0,
        "cached_video": 0,
        "cached_static": 0,
        "upgraded_to_video": 0,
        "upgraded_from_static": 0,
        "v4_preview_endpoint_hits": 0,
        "compiled_previews": 0,
        "compiled_failed": 0,
        "compiled_failed_sample": compiled_failed_sample,
        "download_failed": 0,
        "failed_reasons": failed_reasons,
        "gif_resolution_histogram": {},
    }
    allowed_exts = tuple(_EXT_RANK.keys())

    def _record_gif_res(data: bytes) -> None:
        dim = _inspect_gif_dimensions(data)
        if dim:
            gif_res_counts[dim] = gif_res_counts.get(dim, 0) + 1

    def _read_gif_dim_from_path(p: Path) -> str:
        try:
            with p.open("rb") as fh:
                return _inspect_gif_dimensions(fh.read(12))
        except OSError:
            return ""

    def _find_best_existing(safe_id: str) -> tuple[str | None, list[Path]]:
        found_paths: list[Path] = []
        best_ext: str | None = None
        best_rank = -1
        for ext in allowed_exts:
            p = preview_dir / f"{safe_id}{ext}"
            try:
                if p.is_file() and p.stat().st_size > 0:
                    found_paths.append(p)
                    rk = _EXT_RANK[ext]
                    if rk > best_rank:
                        best_rank = rk
                        best_ext = ext
            except OSError:
                continue
        return best_ext, found_paths

    def _apply_local(eff: dict[str, Any], safe_id: str, ext: str) -> None:
        local_url = f"{_MEDIA_API_PREFIX}/cloud_previews_v2/{safe_id}{ext}"
        if ext in (".mp4", ".webm"):
            eff["video_url"] = local_url
            eff["preview_url"] = ""
            eff["is_static_preview"] = False
            summary["cached_video"] += 1
        else:
            eff["preview_url"] = local_url
            eff["video_url"] = ""
            if ext in (".gif", ".webp"):
                eff["is_static_preview"] = False
                summary["cached_gif"] += 1
            else:
                eff["is_static_preview"] = True
                summary["cached_static"] += 1

    def _write_and_cleanup(safe_id: str, ext: str, data: bytes, old_paths: list[Path]) -> None:
        out_path = preview_dir / f"{safe_id}{ext}"
        out_path.write_bytes(data)
        for old_p in old_paths:
            if old_p != out_path:
                try:
                    old_p.unlink(missing_ok=True)
                except OSError:
                    pass

    async def _process_one(eff: dict[str, Any]) -> None:
        nonlocal cached_count
        if not isinstance(eff, dict):
            return
        safe_id = re.sub(
            r"[^a-zA-Z0-9_-]", "", str(eff.get("cloud_uuid") or eff.get("id") or "")
        )[:64]
        if not safe_id:
            eff.pop("preview_candidates", None)
            return

        # Collect candidate remote URLs (ignore already-local media paths)
        remote_cands: list[tuple[int, str]] = []
        raw_pool: list[Any] = [
            *(eff.get("preview_candidates") or ()),
            eff.get("video_url"),
            eff.get("preview_url"),
            eff.get("remote_preview_url"),
        ]
        for raw_u in raw_pool:
            u = str(raw_u or "").strip()
            if not u or u.startswith((f"{_MEDIA_API_PREFIX}/", f"{_LEGACY_MEDIA_STATIC_PATH}/")):
                continue
            if not u.startswith(("http://", "https://")):
                continue
            u_ext = _preview_url_ext(u)
            # Extensionless contentUrl gets rank 2 so it is tried BEFORE static .jpg (rank 1)
            rk = _EXT_RANK.get(u_ext, 2)
            if all(existing_u != u for _, existing_u in remote_cands):
                remote_cands.append((rk, u))

        # Stable sort descending: .mp4/.webm (5) > .webp (4) > .gif (3) > unknown (2) > .png/.jpg (1)
        remote_cands.sort(key=lambda pair: -pair[0])
        best_remote_rank = remote_cands[0][0] if remote_cands else 0
        best_remote_url = remote_cands[0][1] if remote_cands else ""

        async with sem:
            existing_ext, existing_paths = await hass.async_add_executor_job(
                _find_best_existing, safe_id
            )
            existing_rank = _EXT_RANK.get(existing_ext, 0) if existing_ext else 0

            # Reuse cached file if it is already at least as good as the best remote URL
            if existing_ext and existing_rank >= best_remote_rank:
                _apply_local(eff, safe_id, existing_ext)
                if existing_ext == ".gif":
                    dim = await hass.async_add_executor_job(
                        _read_gif_dim_from_path, preview_dir / f"{safe_id}{existing_ext}"
                    )
                    if dim:
                        gif_res_counts[dim] = gif_res_counts.get(dim, 0) + 1
                cached_count += 1
                eff.pop("preview_candidates", None)
                return

            if not best_remote_url:
                if existing_ext:
                    _apply_local(eff, safe_id, existing_ext)
                    if existing_ext == ".gif":
                        dim = await hass.async_add_executor_job(
                            _read_gif_dim_from_path, preview_dir / f"{safe_id}{existing_ext}"
                        )
                        if dim:
                            gif_res_counts[dim] = gif_res_counts.get(dim, 0) + 1
                    cached_count += 1
                else:
                    eff["preview_url"] = ""
                    eff["video_url"] = ""
                eff.pop("preview_candidates", None)
                return

            # Try downloading candidates in descending quality order
            data: bytes | None = None
            ext = ""
            last_reason = "net_err"
            for _, cand_url in remote_cands:
                data, ext, last_reason = await cloud.download_preview_with_reason(cand_url)
                if data is not None:
                    break

            if data is None:
                summary["download_failed"] += 1
                failed_reasons[last_reason] = failed_reasons.get(last_reason, 0) + 1
                if existing_ext:
                    _apply_local(eff, safe_id, existing_ext)
                    cached_count += 1
                else:
                    # Clear unreachable remote URLs so panel shows honest cloud placeholder
                    eff["preview_url"] = ""
                    eff["video_url"] = ""
                eff.pop("preview_candidates", None)
                return

            new_rank = _EXT_RANK.get(ext, 0)
            if existing_ext in (".gif", ".webp") and ext in (".mp4", ".webm"):
                summary["upgraded_to_video"] += 1
            elif existing_ext and existing_rank == 1 and new_rank >= 3:
                summary["upgraded_from_static"] += 1
            try:
                await hass.async_add_executor_job(
                    _write_and_cleanup, safe_id, ext, data, existing_paths
                )
            except OSError as err:
                _LOGGER.debug("Failed writing preview cache %s: %s", safe_id, err)
                if existing_ext:
                    _apply_local(eff, safe_id, existing_ext)
                    cached_count += 1
                eff.pop("preview_candidates", None)
                return

            if ext == ".gif":
                _record_gif_res(data)
            _apply_local(eff, safe_id, ext)
            cached_count += 1
            eff.pop("preview_candidates", None)

    await asyncio.gather(*(_process_one(eff) for eff in cloud_effects[:600]))

    # Probe dedicated Twinkly Cloud GET /v4/effects/source/preview/{uuid} for remaining missing/static effects
    await _async_fetch_v4_endpoint_previews(
        hass, cloud, cloud_effects, preview_dir, summary, gif_res_counts
    )

    # Synthesize missing/static animated previews via Twinkly Cloud compile API (custom first, max 30)
    await _async_synthesize_missing_cloud_previews(
        hass, cloud, cloud_effects, preview_dir, summary, gif_res_counts
    )

    # Sort top 15 GIF resolution buckets
    top_res = sorted(gif_res_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
    summary["gif_resolution_histogram"] = {k: v for k, v in top_res}
    return cached_count, summary


async def _async_fetch_v4_endpoint_previews(
    hass: HomeAssistant,
    cloud: TwinklyCloudClient,
    cloud_effects: list[dict[str, Any]],
    preview_dir: Path,
    summary: dict[str, Any],
    gif_res_counts: dict[str, int],
) -> None:
    """Query GET /v4/effects/source/preview/{uuid} for cloud effects still lacking animated media."""
    if not cloud.token:
        return
    candidates: list[dict[str, Any]] = []
    for eff in cloud_effects:
        if not isinstance(eff, dict) or not str(eff.get("cloud_uuid") or "").strip():
            continue
        v_url = str(eff.get("video_url") or "")
        p_url = str(eff.get("preview_url") or "")
        has_animated = bool(v_url) or _preview_url_ext(p_url) in (".gif", ".webp")
        if not has_animated:
            candidates.append(eff)
    if not candidates:
        return
    candidates.sort(key=lambda e: (0 if e.get("is_user_custom") else 1))
    batch = candidates[:40]
    sem = asyncio.Semaphore(6)

    def _write_replace(safe_id: str, ext: str, data: bytes) -> None:
        out_path = preview_dir / f"{safe_id}{ext}"
        out_path.write_bytes(data)
        for old_ext in _EXT_RANK:
            if old_ext != ext:
                old_p = preview_dir / f"{safe_id}{old_ext}"
                if old_p.exists():
                    try:
                        old_p.unlink(missing_ok=True)
                    except OSError:
                        pass

    async def _probe_one(eff: dict[str, Any]) -> None:
        source_uuid = str(eff.get("cloud_uuid") or "").strip()
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", source_uuid)[:64]
        if not safe_id:
            return
        async with sem:
            data, ext, _, urls = await cloud.fetch_effect_preview(source_uuid)
            if data is None and urls:
                ranked = sorted(
                    ((_EXT_RANK.get(_preview_url_ext(u), 2), u) for u in urls),
                    key=lambda pair: -pair[0],
                )
                for _, cand_u in ranked:
                    data, ext, _ = await cloud.download_preview_with_reason(cand_u)
                    if data is not None:
                        break
            if data is None or ext not in _EXT_RANK:
                return
            try:
                await hass.async_add_executor_job(_write_replace, safe_id, ext, data)
            except OSError:
                return
            local_url = f"{_MEDIA_API_PREFIX}/cloud_previews_v2/{safe_id}{ext}"
            had_static = _preview_url_ext(str(eff.get("preview_url") or "")) in (".png", ".jpg", ".jpeg")
            if had_static and summary.get("cached_static", 0) > 0:
                summary["cached_static"] -= 1
            if ext in (".mp4", ".webm"):
                eff["video_url"] = local_url
                eff["preview_url"] = ""
                eff["is_static_preview"] = False
                summary["cached_video"] += 1
            else:
                eff["preview_url"] = local_url
                eff["video_url"] = ""
                if ext in (".gif", ".webp"):
                    eff["is_static_preview"] = False
                    summary["cached_gif"] += 1
                    if ext == ".gif":
                        dim = _inspect_gif_dimensions(data)
                        if dim:
                            gif_res_counts[dim] = gif_res_counts.get(dim, 0) + 1
                else:
                    eff["is_static_preview"] = True
                    summary["cached_static"] += 1
            summary["v4_preview_endpoint_hits"] += 1

    await asyncio.gather(*(_probe_one(eff) for eff in batch))


async def _async_synthesize_missing_cloud_previews(
    hass: HomeAssistant,
    cloud: TwinklyCloudClient,
    cloud_effects: list[dict[str, Any]],
    preview_dir: Path,
    summary: dict[str, Any],
    gif_res_counts: dict[str, int],
) -> None:
    """Compile animated GIF previews for cloud effects still missing animated local media."""
    candidates: list[dict[str, Any]] = []
    for eff in cloud_effects:
        if not isinstance(eff, dict):
            continue
        if not str(eff.get("cloud_uuid") or "").strip():
            continue
        v_url = str(eff.get("video_url") or "")
        p_url = str(eff.get("preview_url") or "")
        has_animated = bool(v_url) or _preview_url_ext(p_url) in (".gif", ".webp")
        if not has_animated:
            candidates.append(eff)

    if not candidates or not cloud.token:
        return

    # Prioritize user's custom cloud effects first
    candidates.sort(key=lambda e: (0 if e.get("is_user_custom") else 1))
    batch = candidates[:30]
    virtual_coords = make_virtual_2d_square_coords(32)
    sem = asyncio.Semaphore(4)
    auth_aborted = False
    failed_sample: list[dict[str, str]] = summary["compiled_failed_sample"]

    def _write_gif_cleanup(safe_id: str, gif_data: bytes) -> None:
        out_path = preview_dir / f"{safe_id}.gif"
        out_path.write_bytes(gif_data)
        for old_ext in (".png", ".jpg", ".jpeg", ".webp"):
            old_p = preview_dir / f"{safe_id}{old_ext}"
            if old_p.exists():
                try:
                    old_p.unlink(missing_ok=True)
                except OSError:
                    pass

    async def _synth_one(eff: dict[str, Any]) -> None:
        nonlocal auth_aborted
        if auth_aborted:
            return
        source_uuid = str(eff.get("cloud_uuid") or "").strip()
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", source_uuid)[:64]
        if not safe_id:
            return
        async with sem:
            if auth_aborted:
                return
            try:
                raw_bytes, frames_count, out_fps, _ = await cloud.compile_cloud_effect(
                    source_uuid=source_uuid,
                    coordinates=virtual_coords,
                    led_profile="RGB",
                    fps=15,
                    fit_mode="cover",
                    layout_source="2d",
                    cloud_type=str(eff.get("cloud_type") or "MEDIA").upper(),
                    capacity=90,
                    timeout_seconds=25.0,
                )
            except TwinklyCloudAuthError as err:
                auth_aborted = True
                summary["compiled_failed"] += 1
                if len(failed_sample) < 10:
                    failed_sample.append({"name": str(eff.get("name") or "")[:32], "reason": str(err)[:120]})
                return
            except Exception as err:
                summary["compiled_failed"] += 1
                if len(failed_sample) < 10:
                    failed_sample.append({"name": str(eff.get("name") or "")[:32], "reason": str(err)[:120]})
                return

            if frames_count < 1 or len(raw_bytes) < 32 * 32 * 3:
                summary["compiled_failed"] += 1
                if len(failed_sample) < 10:
                    failed_sample.append({"name": str(eff.get("name") or "")[:32], "reason": "empty_frames"})
                return

            try:
                gif_data = await hass.async_add_executor_job(
                    encode_rgb_frames_to_gif, raw_bytes, 32, 32, frames_count, out_fps, 96
                )
                await hass.async_add_executor_job(_write_gif_cleanup, safe_id, gif_data)
            except Exception as err:
                summary["compiled_failed"] += 1
                if len(failed_sample) < 10:
                    failed_sample.append({"name": str(eff.get("name") or "")[:32], "reason": str(err)[:120]})
                return

            had_static = _preview_url_ext(str(eff.get("preview_url") or "")) in (".png", ".jpg", ".jpeg")
            if had_static and summary.get("cached_static", 0) > 0:
                summary["cached_static"] -= 1
            eff["preview_url"] = f"{_MEDIA_API_PREFIX}/cloud_previews_v2/{safe_id}.gif"
            eff["video_url"] = ""
            eff["is_static_preview"] = bool(frames_count <= 1)
            dim = _inspect_gif_dimensions(gif_data)
            if dim:
                gif_res_counts[dim] = gif_res_counts.get(dim, 0) + 1
            summary["compiled_previews"] += 1
            summary["cached_gif"] += 1

    await asyncio.gather(*(_synth_one(eff) for eff in batch))


async def _async_try_refresh_cloud_token(
    hass: HomeAssistant,
    domain_data: dict[str, Any],
    cloud: TwinklyCloudClient,
) -> bool:
    """Attempt to refresh the Twinkly Cloud Bearer token using the persisted refresh token."""
    auth_state = domain_data.get("cloud_auth", {})
    rt = str(auth_state.get("refresh_token") or "")
    if not rt:
        return False
    cloud.set_refresh_token(rt)
    refreshed = await cloud.refresh_access_token()
    if refreshed and cloud.token:
        auth_state["token"] = cloud.token
        if cloud.refresh_token:
            auth_state["refresh_token"] = cloud.refresh_token
        await _async_save_cloud_auth(hass)
        return True
    return False


async def _async_get_or_compile_cloud_movie(
    hass: HomeAssistant,
    domain_data: dict[str, Any],
    target_coord: TwinklyProCoordinator,
    cloud_effect: dict[str, Any],
    fit_mode: str,
) -> tuple[bytes, int, int, str]:
    """Fetch compiled Twinkly Cloud binary from disk cache or compile via /v3/effects/build/inline."""
    movie_cache: TwinklyMovieCache | None = domain_data.get("movie_cache")
    eff_id = str(cloud_effect.get("id") or "")
    source_uuid = str(cloud_effect.get("cloud_uuid") or "").strip()
    if not source_uuid:
        raise ValueError("Cloud effect is missing cloud_uuid")

    clean_fit = normalize_fit_mode(fit_mode, "cover")
    gestalt = await target_coord.client.get_gestalt()
    layout = await target_coord.client.get_layout()
    if not layout.coordinates:
        raise ValueError("Device has no LED layout coordinates for cloud compilation")

    mac = (gestalt.mac or target_coord.coord_id).lower()
    layout_hash = compute_layout_hash(layout.coordinates)
    profile = (gestalt.led_profile or "RGB").upper()
    bpl = 4 if profile == "RGBW" else (gestalt.bytes_per_led or 3)
    req_fps = max(MIN_FPS, min(MAX_FPS, int(cloud_effect.get("fps") or 20)))
    cloud_type = str(cloud_effect.get("cloud_type") or "MEDIA").upper()

    cache_key = ""
    if movie_cache is not None:
        cache_key = TwinklyMovieCache.make_key(
            mac=mac,
            layout_hash=layout_hash,
            effect_id=eff_id,
            fit_mode=clean_fit,
            params_hash="cloud_v3",
            fps=req_fps,
            duration=float(cloud_effect.get("duration") or 6.0),
            bytes_per_led=bpl,
            color_profile=profile,
        )
        cached = await hass.async_add_executor_job(movie_cache.get, cache_key)
        if cached is not None:
            return cached.raw_bytes, cached.frames_number, cached.fps, cached.unique_id

    token = str(domain_data.get("cloud_auth", {}).get("token") or "")
    if not token:
        raise ValueError("Токен Twinkly Cloud не настроен. Войдите через ☁️ Облако.")

    cloud = TwinklyCloudClient(session=async_get_clientsession(hass))
    cloud.set_token(token)
    try:
        try:
            raw_bytes, frames_count, out_fps, compiled_id = await cloud.compile_cloud_effect(
                source_uuid=source_uuid,
                coordinates=layout.coordinates,
                led_profile=profile,
                fps=req_fps,
                fit_mode=clean_fit,
                layout_source=layout.source or "2d",
                cloud_type=cloud_type,
            )
        except TwinklyCloudAuthError:
            if await _async_try_refresh_cloud_token(hass, domain_data, cloud):
                raw_bytes, frames_count, out_fps, compiled_id = await cloud.compile_cloud_effect(
                    source_uuid=source_uuid,
                    coordinates=layout.coordinates,
                    led_profile=profile,
                    fps=req_fps,
                    fit_mode=clean_fit,
                    layout_source=layout.source or "2d",
                    cloud_type=cloud_type,
                )
            else:
                raise
    except TwinklyCloudAuthError as auth_err:
        domain_data["cloud_auth"]["token"] = ""
        await _async_save_cloud_auth(hass)
        raise RuntimeError(
            "Срок действия токена Twinkly Cloud истёк. Войдите снова через ☁️ Облако."
        ) from auth_err
    except Exception as orig_err:
        # Fallback for retired v2-only MEDIA effects: compile locally from cached preview image/GIF if Pillow is available
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", source_uuid)[:64]
        preview_dir = Path(hass.config.path(".storage", "twinkly_pro_media", "cloud_previews_v2"))
        fallback_compiled: tuple[bytes, int, int, str] | None = None
        for ext in (".gif", ".webp", ".png", ".jpg", ".jpeg"):
            cand_path = preview_dir / f"{safe_id}{ext}"
            if cand_path.is_file():
                decoded = await hass.async_add_executor_job(
                    _decode_local_image_to_grid, cand_path, 32, 120
                )
                if decoded is not None:
                    grid_frames, grid_fps = decoded
                    raw_fb, fc_fb, _ = await hass.async_add_executor_job(
                        lambda gf=grid_frames, gfps=grid_fps: compile_2d_grid_movie(
                            gf,
                            coordinates=layout.coordinates,
                            fps=gfps,
                            bytes_per_led=bpl,
                            fit_mode=clean_fit,
                            color_profile=profile,
                        )
                    )
                    fallback_compiled = (raw_fb, fc_fb, grid_fps, f"fb_{safe_id[:16]}")
                    break
        if fallback_compiled is None:
            raise orig_err
        raw_bytes, frames_count, out_fps, compiled_id = fallback_compiled
        _LOGGER.info("Compiled cloud effect %s locally from cached preview after cloud error: %s", eff_id, orig_err)
    uid = compiled_id or str(uuid.uuid4())
    if movie_cache is not None and cache_key:
        await hass.async_add_executor_job(
            movie_cache.put,
            cache_key,
            raw_bytes,
            frames_count,
            out_fps,
            uid,
            {
                "mac": mac,
                "layout_hash": layout_hash,
                "effect_id": eff_id,
                "preset": str(cloud_effect.get("preset") or "rainbow_wave"),
                "fit_mode": clean_fit,
                "params_hash": "cloud_v3",
            },
        )
    return raw_bytes, frames_count, out_fps, uid


async def _async_run_cloud_sync(
    hass: HomeAssistant,
    email: str = "",
    password: str = "",
    precompile: bool = False,
) -> dict[str, Any]:
    """Authenticate (if credentials provided) and sync Twinkly Cloud effects catalog."""
    domain_data = await _async_ensure_stores_loaded(hass)
    auth_state = domain_data["cloud_auth"]
    session = async_get_clientsession(hass)
    cloud = TwinklyCloudClient(session=session)

    logged_in = False
    fresh_login = False
    if email and password:
        logged_in = await cloud.login(email, password)
        if not logged_in:
            raise ValueError("Не удалось войти в аккаунт Twinkly Cloud (проверьте email и пароль)")
        auth_state["email"] = email.strip()
        auth_state["token"] = cloud.token or ""
        if cloud.refresh_token:
            auth_state["refresh_token"] = cloud.refresh_token
        await _async_save_cloud_auth(hass)
        fresh_login = True
    elif auth_state.get("token"):
        cloud.set_token(auth_state["token"])
        cloud.set_refresh_token(auth_state.get("refresh_token"))
        logged_in = True
    else:
        return {
            "authenticated": False,
            "email": auth_state.get("email", ""),
            "last_sync": domain_data["studio_data"].get("last_cloud_sync", ""),
            "cloud_effects_count": len(domain_data["studio_data"].get("cloud_effects", [])),
            "cached_previews": 0,
            "message": "Токен Twinkly Cloud не настроен. Войдите в аккаунт для синхронизации.",
        }

    result = await cloud.fetch_cloud_effects_catalog(verbose_log=True)
    if result.get("token_expired") and not fresh_login:
        if await _async_try_refresh_cloud_token(hass, domain_data, cloud):
            result = await cloud.fetch_cloud_effects_catalog(verbose_log=True)
    if result.get("token_expired"):
        auth_state["token"] = ""
        await _async_save_cloud_auth(hass)
        return {
            "authenticated": False,
            "token_expired": True,
            "email": auth_state.get("email", ""),
            "last_sync": domain_data["studio_data"].get("last_cloud_sync", ""),
            "cloud_effects_count": len(domain_data["studio_data"].get("cloud_effects", [])),
            "cloud_packs_count": len(domain_data["studio_data"].get("cloud_packs", [])),
            "cloud_scenes_count": len(domain_data["studio_data"].get("cloud_scenes", [])),
            "cached_previews": 0,
            "diagnostics": result.get("diagnostics", {}),
            "message": "Срок действия токена Twinkly Cloud истёк. Войдите снова.",
        }

    studio = domain_data["studio_data"]
    studio["cloud_effects"] = result.get("cloud_effects", [])
    studio["cloud_packs"] = result.get("cloud_packs", [])
    studio["cloud_scenes"] = result.get("cloud_scenes", [])
    studio["cloud_tags"] = result.get("cloud_tags", [])
    studio["last_cloud_sync"] = result.get(
        "synced_at", datetime.now(timezone.utc).isoformat()
    )
    studio["cloud_diagnostics"] = result.get("diagnostics", {})

    # Merge official cloud favorites (userAttributes.preferred) into local favorites list
    favs_list: list[str] = list(studio.get("favorites") or [])
    favs_set = set(favs_list)
    for eff in studio["cloud_effects"]:
        if isinstance(eff, dict) and eff.get("cloud_favorite") is True:
            eff_id = str(eff.get("id") or "")
            if eff_id and eff_id not in favs_set:
                favs_set.add(eff_id)
                favs_list.append(eff_id)
    studio["favorites"] = favs_list

    # Cache all real animated previews locally on disk before persisting studio_data
    cached_previews, preview_cache_summary = await _async_cache_cloud_previews(
        hass, cloud, studio["cloud_effects"]
    )
    if isinstance(studio["cloud_diagnostics"], dict):
        studio["cloud_diagnostics"]["preview_cache_summary"] = preview_cache_summary
    await _async_save_studio_data(hass)

    precompiled_count = 0
    if precompile:
        all_gallery = _build_merged_gallery(domain_data)
        target_ids = [
            str(e["id"])
            for e in all_gallery
            if e.get("source") != "cloud"
        ]
        if target_ids:
            stats = await _async_precompile_effects(hass, effect_ids=target_ids)
            precompiled_count = int(stats.get("compiled_variants", 0))

    return {
        "authenticated": bool(result.get("authenticated", logged_in)),
        "email": auth_state.get("email", ""),
        "last_sync": studio["last_cloud_sync"],
        "cloud_effects_count": len(studio["cloud_effects"]),
        "cloud_packs_count": len(studio["cloud_packs"]),
        "cloud_scenes_count": len(studio["cloud_scenes"]),
        "cached_previews": cached_previews,
        "diagnostics": studio["cloud_diagnostics"],
        "precompiled_variants": precompiled_count,
    }


async def _async_precompile_effects(
    hass: HomeAssistant,
    effect_ids: list[str] | None = None,
    entry_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Pre-compile selected effects in all 3 fit modes (`cover`, `contain`, `stretch`) into disk cache."""
    domain_data = await _async_ensure_stores_loaded(hass)
    movie_cache: TwinklyMovieCache = domain_data["movie_cache"]
    gallery = _build_merged_gallery(domain_data)
    explicit_ids = bool(effect_ids)
    if effect_ids:
        id_set = set(effect_ids)
        selected_effects = [e for e in gallery if str(e.get("id")) in id_set]
    else:
        selected_effects = [e for e in gallery if e.get("source") != "cloud"]

    coordinators = _sync_active_coordinators(hass)
    target_coords: list[TwinklyProCoordinator] = []
    for eid, coord in coordinators.items():
        if coord.is_music_dongle:
            continue
        if entry_ids and eid not in entry_ids:
            continue
        target_coords.append(coord)

    compiled_variants = 0
    cloud_effects_compiled = 0
    cloud_sem = asyncio.Semaphore(2)
    for coord in target_coords:
        snap = coord.data
        if not snap or not snap.layout.coordinates:
            continue
        mac = snap.gestalt.mac or coord.coord_id
        coords = snap.layout.coordinates
        bpl = snap.gestalt.bytes_per_led or 3
        profile = snap.gestalt.led_profile or "RGB"
        for eff in selected_effects:
            eff_id = str(eff.get("id") or "")
            if eff.get("source") == "cloud" and eff.get("cloud_uuid"):
                if not explicit_ids:
                    continue
                if cloud_effects_compiled >= 15:
                    continue
                cloud_effects_compiled += 1

                async def _compile_cloud_mode(c_eff: dict[str, Any], fm: str, t_coord: TwinklyProCoordinator) -> bool:
                    async with cloud_sem:
                        try:
                            await _async_get_or_compile_cloud_movie(
                                hass, domain_data, t_coord, c_eff, fm
                            )
                            return True
                        except Exception as err:
                            _LOGGER.warning(
                                "Cloud precompile failed for %s (%s): %s",
                                c_eff.get("id"),
                                fm,
                                err,
                            )
                            return False

                results = await asyncio.gather(
                    *(_compile_cloud_mode(eff, fm, coord) for fm in VALID_FIT_MODES)
                )
                compiled_variants += sum(1 for ok in results if ok)
                continue

            preset = str(eff.get("preset") or "rainbow_wave")
            if preset not in BUILTIN_EFFECT_PRESETS:
                preset = "rainbow_wave"
            fps = int(eff.get("fps") or 20)
            duration = float(eff.get("duration") or 6.0)
            params = validate_effect_params(eff.get("params"))
            res = await hass.async_add_executor_job(
                movie_cache.compile_and_cache_all_modes,
                mac,
                coords,
                bpl,
                profile,
                eff_id,
                preset,
                fps,
                duration,
                params,
                VALID_FIT_MODES,
            )
            compiled_variants += len(res)

    return {
        "devices_processed": len(target_coords),
        "effects_processed": len(selected_effects),
        "compiled_variants": compiled_variants,
        "cache_stats": await _async_cache_stats(hass, movie_cache),
    }


async def _async_apply_scene_by_id(
    hass: HomeAssistant, scene_id: str
) -> dict[str, Any]:
    """Apply a preset scene ('all_on', 'all_off') or a saved user installation scene."""
    coordinators = _sync_active_coordinators(hass)
    if scene_id == "all_off":
        tasks = [
            c.async_set_mode("off")
            for c in coordinators.values()
            if not c.is_music_dongle and c.data and c.data.online
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return {"scene_id": scene_id, "applied": len(tasks)}

    if scene_id == "all_on":
        tasks = [
            c.async_set_mode("playlist" if (c.data and c.data.playlist.entries) else "movie")
            for c in coordinators.values()
            if not c.is_music_dongle and c.data and c.data.online
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return {"scene_id": scene_id, "applied": len(tasks)}

    domain_data = await _async_ensure_stores_loaded(hass)
    scenes = domain_data["studio_data"].get("user_scenes") or []
    matched = next((s for s in scenes if str(s.get("id")) == scene_id), None)
    if not matched:
        raise ValueError(f"Scene '{scene_id}' not found")

    applied = 0
    for item in matched.get("devices") or []:
        eid = str(item.get("entry_id") or "")
        coord = coordinators.get(eid)
        if not coord or coord.is_music_dongle or not coord.data or not coord.data.online:
            continue
        mode = str(item.get("mode") or "off")
        bri = item.get("brightness")
        try:
            if bri is not None:
                await coord.async_set_brightness(int(bri))
            if mode == "color" and isinstance(item.get("color"), dict):
                col = item["color"]
                await coord.async_set_color(
                    red=int(col.get("red", 255)),
                    green=int(col.get("green", 255)),
                    blue=int(col.get("blue", 255)),
                    white=int(col["white"]) if col.get("white") is not None else None,
                )
            elif mode == "movie" and item.get("current_movie_id") is not None:
                await coord.async_select_movie(int(item["current_movie_id"]))
            else:
                await coord.async_set_mode(mode)
            applied += 1
        except Exception as err:
            _LOGGER.warning("Scene '%s' failed on %s: %s", scene_id, eid, err)
    return {"scene_id": scene_id, "applied": applied}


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
    """Rebuild hass.data[DOMAIN]['coordinators'] strictly from active ConfigEntries."""
    domain_data = _ensure_domain_data(hass)
    entry_coordinators: dict[str, list[TwinklyProCoordinator]] = (
        domain_data.setdefault("entry_coordinators", {})
    )
    old_coordinators: dict[str, TwinklyProCoordinator] = domain_data.get(
        "coordinators", {}
    )

    active_entries = hass.config_entries.async_entries(DOMAIN)
    active_entry_ids = {e.entry_id for e in active_entries}

    for eid in list(entry_coordinators.keys()):
        if eid not in active_entry_ids:
            stale_list = entry_coordinators.pop(eid, [])
            for c in stale_list:
                hass.async_create_task(c.async_shutdown())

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
    _ensure_domain_data(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Twinkly Pro from a config entry (supports single or multi-device entries)."""
    from homeassistant.helpers import device_registry as dr
    from .coordinator import TwinklyProCoordinator

    domain_data = await _async_ensure_stores_loaded(hass)
    domain_data.setdefault("entry_coordinators", {})
    forwarded_entries: set[str] = domain_data.setdefault("forwarded_entries", set())

    all_entries = hass.config_entries.async_entries(DOMAIN)
    raw_devices = entry.data.get(CONF_DEVICES)
    is_multi_entry = isinstance(raw_devices, list) and len(raw_devices) > 1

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
                    if single_host:
                        for c in (
                            domain_data.get("entry_coordinators", {})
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

    domain_data["entry_coordinators"][entry.entry_id] = entry_coords
    _sync_active_coordinators(hass)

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

    _async_register_services(hass)
    _async_register_websocket_api(hass)
    await _async_register_studio_panel(hass)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    # Schedule daily 24h cloud effects sync (once per HA instance)
    if domain_data.get("cloud_sync_unsub") is None:

        async def _daily_sync(_now: Any) -> None:
            if domain_data.get("cloud_auth", {}).get("token"):
                try:
                    await _async_run_cloud_sync(hass, precompile=False)
                except Exception as err:
                    _LOGGER.debug("Scheduled Twinkly Cloud sync failed: %s", err)

        domain_data["cloud_sync_unsub"] = async_track_time_interval(
            hass, _daily_sync, _CLOUD_SYNC_INTERVAL
        )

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
            unsub = domain_data.pop("cloud_sync_unsub", None)
            if callable(unsub):
                unsub()
            if domain_data.get("panel_registered"):
                try:
                    frontend.async_remove_panel(hass, PANEL_URL_PATH)
                except Exception as err:
                    _LOGGER.debug("Failed removing Twinkly Studio panel: %s", err)
                domain_data["panel_registered"] = False
            for svc in (
                SERVICE_SET_MODE,
                SERVICE_UPLOAD_GENERATED_MOVIE,
                SERVICE_SET_PLAYLIST,
                SERVICE_START_RT_EFFECT,
                SERVICE_STOP_RT_EFFECT,
                SERVICE_CONFIGURE_SYNC_GROUP,
                SERVICE_APPLY_SCENE,
                SERVICE_DELETE_ALL_EFFECTS,
                SERVICE_SYNC_CLOUD_CATALOG,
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
        fit_mode = normalize_fit_mode(call.data.get("fit_mode"), "stretch")
        params = validate_effect_params(
            {
                "primary_color": call.data.get("primary_color", "#ff007f"),
                "secondary_color": call.data.get("secondary_color", "#00e5ff"),
                "tertiary_color": call.data.get("tertiary_color", "#7c00ff"),
                "speed": call.data.get("speed", 1.0),
                "scale": call.data.get("scale", 1.0),
                "fit_mode": fit_mode,
            }
        )
        await coord.async_upload_generated_movie(
            name=str(call.data.get("name", "Studio Effect"))[:32],
            preset=str(call.data.get("preset", "rainbow_wave")),
            duration_seconds=float(call.data.get("duration_seconds", 6.0)),
            fps=int(call.data.get("fps", 20)),
            params=params,
            activate=True,
            fit_mode=fit_mode,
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
        fit_mode = normalize_fit_mode(call.data.get("fit_mode"), "stretch")
        params = validate_effect_params(
            {
                "primary_color": call.data.get("primary_color", "#ff007f"),
                "secondary_color": call.data.get("secondary_color", "#00e5ff"),
                "speed": call.data.get("speed", 1.0),
                "scale": call.data.get("scale", 1.0),
                "fit_mode": fit_mode,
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
        compat_mode = 1 if call.data.get("compat_mode") else 0
        await _async_configure_group_internal(
            hass, master_id, slave_ids, compat_mode=compat_mode
        )

    async def handle_apply_scene(call: ServiceCall) -> None:
        await _async_apply_scene_by_id(hass, str(call.data["scene_id"]))

    async def handle_delete_all_effects(call: ServiceCall) -> None:
        coord = _resolve_coordinator(hass, call.data.get("entry_id"))
        if coord:
            await coord.async_delete_all_effects(
                include_group=bool(call.data.get("include_group", False))
            )

    async def handle_sync_cloud_catalog(call: ServiceCall) -> None:
        await _async_run_cloud_sync(
            hass,
            precompile=bool(call.data.get("precompile", False)),
        )

    preset_validator = vol.In(list(BUILTIN_EFFECT_PRESETS.keys()))
    fit_validator = vol.In(list(VALID_FIT_MODES))

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_MODE,
        handle_set_mode,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): str,
                vol.Required("mode"): vol.In(ALL_MODES),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPLOAD_GENERATED_MOVIE,
        handle_upload_generated_movie,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): str,
                vol.Optional("name", default="Studio Effect"): vol.All(
                    str, vol.Length(min=1, max=32)
                ),
                vol.Required("preset"): preset_validator,
                vol.Optional("duration_seconds", default=6.0): vol.All(
                    vol.Coerce(float), vol.Range(min=MIN_DURATION, max=MAX_DURATION)
                ),
                vol.Optional("fps", default=20): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_FPS, max=MAX_FPS)
                ),
                vol.Optional("fit_mode", default="stretch"): fit_validator,
                vol.Optional("primary_color", default="#ff007f"): str,
                vol.Optional("secondary_color", default="#00e5ff"): str,
                vol.Optional("tertiary_color", default="#7c00ff"): str,
                vol.Optional("speed", default=1.0): vol.All(
                    vol.Coerce(float), vol.Range(min=0.1, max=5.0)
                ),
                vol.Optional("scale", default=1.0): vol.All(
                    vol.Coerce(float), vol.Range(min=0.2, max=5.0)
                ),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_PLAYLIST,
        handle_set_playlist,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): str,
                vol.Required("entries"): [
                    vol.Schema(
                        {
                            vol.Required("unique_id"): vol.All(
                                str, vol.Length(min=1, max=128)
                            ),
                            vol.Optional("duration", default=30): vol.All(
                                vol.Coerce(int), vol.Range(min=1, max=3600)
                            ),
                        },
                        extra=vol.ALLOW_EXTRA,
                    )
                ],
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_START_RT_EFFECT,
        handle_start_rt_effect,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): str,
                vol.Required("preset"): preset_validator,
                vol.Optional("fps", default=25): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_FPS, max=MAX_FPS)
                ),
                vol.Optional("fit_mode", default="stretch"): fit_validator,
                vol.Optional("primary_color", default="#ff007f"): str,
                vol.Optional("secondary_color", default="#00e5ff"): str,
                vol.Optional("speed", default=1.0): vol.All(
                    vol.Coerce(float), vol.Range(min=0.1, max=5.0)
                ),
                vol.Optional("scale", default=1.0): vol.All(
                    vol.Coerce(float), vol.Range(min=0.2, max=5.0)
                ),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_STOP_RT_EFFECT,
        handle_stop_rt_effect,
        schema=vol.Schema({vol.Optional("entry_id"): str}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CONFIGURE_SYNC_GROUP,
        handle_configure_sync_group,
        schema=vol.Schema(
            {
                vol.Required("master_entry_id"): str,
                vol.Optional("slave_entry_ids", default=[]): [str],
                vol.Optional("compat_mode", default=False): bool,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_APPLY_SCENE,
        handle_apply_scene,
        schema=vol.Schema({vol.Required("scene_id"): vol.All(str, vol.Length(min=1))}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DELETE_ALL_EFFECTS,
        handle_delete_all_effects,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): str,
                vol.Optional("include_group", default=False): bool,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_CLOUD_CATALOG,
        handle_sync_cloud_catalog,
        schema=vol.Schema({vol.Optional("precompile", default=False): bool}),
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
    compat_mode: int = 0,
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
        targets_to_disband: list[TwinklyProCoordinator] = [master_coord]
        master_group_uid = master_coord.data.sync.group_uid if master_coord.data else ""
        master_uuid = master_coord.data.gestalt.uuid if master_coord.data else ""
        for coord in coordinators.values():
            if (
                coord is master_coord
                or coord.is_music_dongle
                or not coord.data
                or not coord.data.online
            ):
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

    group_uid = uuid.uuid4().hex[:16]
    master_gestalt = await master_coord.client.get_gestalt()
    master_uuid = master_gestalt.uuid
    clean_compat = 1 if compat_mode else 0

    modified_states: list[tuple[TwinklyProCoordinator, SyncInfo]] = []
    try:
        prev_master = master_coord.data.sync if master_coord.data else SyncInfo()
        async with master_coord._cmd_lock:
            await master_coord.client.set_sync(
                mode="master", group_uid=group_uid, compat_mode=clean_compat
            )
        modified_states.append((master_coord, prev_master))

        for idx, slave_coord in enumerate(unique_slaves, start=1):
            prev_slave = slave_coord.data.sync if slave_coord.data else SyncInfo()
            async with slave_coord._cmd_lock:
                await slave_coord.client.set_sync(
                    mode="slave",
                    group_uid=group_uid,
                    master_uid=master_uuid,
                    slave_id=idx,
                    compat_mode=clean_compat,
                )
            modified_states.append((slave_coord, prev_slave))
    except Exception:
        await _rollback_sync_states(modified_states)
        raise

    await asyncio.gather(
        master_coord.async_request_refresh(),
        *(s.async_request_refresh() for s in unique_slaves),
    )

    return {
        "group_uid": group_uid,
        "mode": "master",
        "slaves": len(unique_slaves),
        "compat_mode": clean_compat,
    }


# -----------------------------------------------------------------------------
# Embedded Twinkly Studio Panel & WebSocket API
# -----------------------------------------------------------------------------


if _HAS_HA:

    class TwinklyProMediaView(HomeAssistantView):
        """Authenticated HTTP view serving cached cloud previews and user-imported media."""

        url = f"{_MEDIA_API_PREFIX}/{{subpath:.+}}"
        name = "api:twinkly_pro:media"
        requires_auth = True

        def __init__(self, hass: HomeAssistant) -> None:
            self.hass = hass

        async def get(self, request: web.Request, subpath: str) -> web.StreamResponse:
            media_root = Path(self.hass.config.path(".storage", "twinkly_pro_media"))
            target = await self.hass.async_add_executor_job(
                resolve_safe_media_path, media_root, subpath
            )
            if target is None:
                return web.Response(status=404)
            return web.FileResponse(
                target,
                headers={
                    "Cache-Control": "private, max-age=3600",
                    "X-Content-Type-Options": "nosniff",
                },
            )


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """React to ConfigEntry OptionsFlow updates (panel visibility, cloud email)."""
    domain_data = await _async_ensure_stores_loaded(hass)
    opt_email = entry.options.get(CONF_CLOUD_EMAIL)
    if isinstance(opt_email, str) and opt_email.strip() != domain_data["cloud_auth"].get("email", ""):
        domain_data["cloud_auth"]["email"] = opt_email.strip()
        await _async_save_cloud_auth(hass)
    await _async_sync_panel_registration(hass)


async def _async_sync_panel_registration(hass: HomeAssistant) -> None:
    """Ensure static JS assets, authenticated media view, and optional sidebar panel match options."""
    domain_data = _ensure_domain_data(hass)

    if not domain_data.get("static_registered"):
        frontend_dir = Path(__file__).parent / "frontend"
        await hass.http.async_register_static_paths(
            [
                StaticPathConfig(
                    PANEL_STATIC_PATH,
                    str(frontend_dir),
                    cache_headers=False,
                ),
            ]
        )
        domain_data["static_registered"] = True

    if _HAS_HA and not domain_data.get("media_view_registered"):
        media_dir = Path(hass.config.path(".storage", "twinkly_pro_media"))
        await hass.async_add_executor_job(
            lambda: media_dir.mkdir(parents=True, exist_ok=True)
        )
        hass.http.register_view(TwinklyProMediaView(hass))
        domain_data["media_view_registered"] = True

    entries = hass.config_entries.async_entries(DOMAIN)
    want_panel = any(bool(e.options.get(CONF_ENABLE_PANEL, True)) for e in entries)
    if want_panel and not domain_data.get("panel_registered"):
        await panel_custom.async_register_panel(
            hass,
            webcomponent_name="twinkly-pro-panel",
            frontend_url_path=PANEL_URL_PATH,
            sidebar_title=PANEL_TITLE,
            sidebar_icon=PANEL_ICON,
            module_url=f"{PANEL_STATIC_PATH}/panel.js?v={VERSION}",
            embed_iframe=False,
            require_admin=False,
        )
        domain_data["panel_registered"] = True
    elif not want_panel and domain_data.get("panel_registered"):
        try:
            frontend.async_remove_panel(hass, PANEL_URL_PATH)
        except Exception as err:
            _LOGGER.debug("Failed removing Twinkly Studio panel: %s", err)
        domain_data["panel_registered"] = False


async def _async_register_studio_panel(hass: HomeAssistant) -> None:
    """Register static frontend assets, authenticated media view, and the Twinkly Studio panel."""
    await _async_sync_panel_registration(hass)


async def _async_serialize_coordinator(
    hass: HomeAssistant,
    entry_id: str,
    coord: TwinklyProCoordinator,
    movie_cache: TwinklyMovieCache | None = None,
) -> dict[str, Any]:
    """Serialize a coordinator's full device snapshot without blocking the event loop."""
    snap = coord.data
    if not snap:
        return {
            "entry_id": entry_id,
            "host": coord.host,
            "online": False,
            "last_error": coord.last_error,
        }
    target = coord.get_target_coordinator()
    cached_effects: dict[str, list[str]] = {}
    if movie_cache is not None and snap.layout.coordinates and not coord.is_music_dongle:
        lh = compute_layout_hash(snap.layout.coordinates)
        mac = snap.gestalt.mac or coord.coord_id
        cached_effects = await hass.async_add_executor_job(
            movie_cache.list_cached_effect_keys, mac, lh
        )

    return {
        "entry_id": entry_id,
        "host": snap.host,
        "online": snap.online,
        "last_error": coord.last_error,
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
        "capabilities": {
            "device_category": snap.capabilities.device_category,
            "generation": snap.capabilities.generation,
            "is_matrix_tiles": snap.capabilities.is_matrix_tiles,
            "supports_music_reactive": snap.capabilities.supports_music_reactive,
            "supports_color_mode": snap.capabilities.supports_color_mode,
            "supports_sync_group": snap.capabilities.supports_sync_group,
        },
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
        "timer": snap.timer.to_dict(),
        "sync": {
            "mode": snap.sync.mode,
            "group_uid": snap.sync.group_uid,
            "master_uid": snap.sync.master_uid,
            "slave_id": snap.sync.slave_id,
            "compat_mode": snap.sync.compat_mode,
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
            "mode": snap.music.mode,
            "auto_mode": snap.music.auto_mode,
            "sensitivity": snap.music.sensitivity,
            "current_driver_id": snap.music.current_driver_id,
            "current_driver_unique_id": snap.music.current_driver_unique_id,
            "current_driverset_id": snap.music.current_driverset_id,
            "driversets": [ds.to_dict() for ds in snap.music.driversets],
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
        "cached_effects": cached_effects,
        "is_rt_streaming": snap.is_rt_streaming,
        "active_rt_preset": snap.active_rt_preset,
    }


def _serialize_cloud_status(
    domain_data: dict[str, Any], *, is_admin: bool = True
) -> dict[str, Any]:
    """Return non-secret cloud sync metadata (hides email and diagnostics from non-admins)."""
    auth = domain_data.get("cloud_auth", {})
    studio = domain_data.get("studio_data", {})
    return {
        "authenticated": bool(auth.get("token")),
        "email": str(auth.get("email") or "") if is_admin else "",
        "last_sync": str(studio.get("last_cloud_sync") or ""),
        "cloud_effects_count": len(studio.get("cloud_effects") or []),
        "cloud_packs_count": len(studio.get("cloud_packs") or []),
        "cloud_scenes_count": len(studio.get("cloud_scenes") or []),
        "diagnostics": (studio.get("cloud_diagnostics") or {}) if is_admin else {},
    }


if _HAS_HA:

    def _async_register_websocket_api(hass: HomeAssistant) -> None:
        """Register WebSocket commands for the Twinkly Studio web panel."""
        domain_data = _ensure_domain_data(hass)
        if domain_data.get("ws_registered"):
            return

        websocket_api.async_register_command(hass, ws_get_state)
        websocket_api.async_register_command(hass, ws_control_device)
        websocket_api.async_register_command(hass, ws_apply_effect)
        websocket_api.async_register_command(hass, ws_save_playlist)
        websocket_api.async_register_command(hass, ws_configure_group)
        websocket_api.async_register_command(hass, ws_precompile_effects)
        websocket_api.async_register_command(hass, ws_cloud_sync)
        websocket_api.async_register_command(hass, ws_studio_data)
        websocket_api.async_register_command(hass, ws_import_media)
        domain_data["ws_registered"] = True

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
            vol.Required("type"): "twinkly_pro/get_state",
        }
    )
    @websocket_api.async_response
    async def ws_get_state(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Return full state of all Twinkly Pro devices, presets, gallery, packs, scenes, and cache."""
        domain_data = await _async_ensure_stores_loaded(hass)
        movie_cache: TwinklyMovieCache | None = domain_data.get("movie_cache")
        coordinators = _sync_active_coordinators(hass)
        is_admin = bool(getattr(getattr(connection, "user", None), "is_admin", True))
        devices = [
            await _async_serialize_coordinator(hass, entry_id, coord, movie_cache=movie_cache)
            for entry_id, coord in coordinators.items()
        ]
        studio = domain_data["studio_data"]
        signed_gallery = _sign_gallery_for_connection(
            hass, connection, _build_merged_gallery(domain_data)
        )
        connection.send_result(
            msg["id"],
            {
                "version": VERSION,
                "is_admin": is_admin,
                "devices": devices,
                "presets": BUILTIN_EFFECT_PRESETS,
                "music_presets": list(MUSIC_PRESET_KEYS),
                "gallery": signed_gallery,
                "packs": _build_merged_packs(domain_data),
                "tags": _build_merged_tags(domain_data),
                "favorites": list(studio.get("favorites") or []),
                "scenes": list(studio.get("user_scenes") or []),
                "cloud_status": _serialize_cloud_status(domain_data, is_admin=is_admin),
                "cache_stats": await _async_cache_stats(hass, movie_cache),
            },
        )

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
        """Execute control actions from the Twinkly Studio web panel."""
        domain_data = await _async_ensure_stores_loaded(hass)
        movie_cache: TwinklyMovieCache | None = domain_data.get("movie_cache")
        coord = _resolve_coordinator(hass, msg["entry_id"])
        if not coord:
            connection.send_error(msg["id"], "not_found", "Device not found")
            return

        action = msg["action"]
        payload = msg.get("payload", {})
        if action in ("delete_all_movies", "rename_device", "set_timer") and not _require_admin_user(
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
            elif action == "select_music_driverset":
                await coord.async_set_music_driverset(int(payload["driverset_id"]))
            elif action == "set_music_auto":
                await coord.async_set_music_auto_mode(bool(payload.get("enabled", True)))
            elif action == "next_music_driver":
                await coord.async_next_music_driver()
            elif action == "set_mic_sensitivity":
                await coord.async_set_mic_sensitivity(int(payload.get("value", 75)))
            elif action == "set_timer":
                await coord.async_set_timer(
                    time_on=int(payload.get("time_on", -1)),
                    time_off=int(payload.get("time_off", -1)),
                )
            elif action == "rename_device":
                await coord.async_rename_device(str(payload.get("name", "")))
            elif action == "delete_all_movies":
                include_group = bool(payload.get("include_group", False))
                cleared = await coord.async_delete_all_effects(
                    include_group=include_group
                )
                coordinators = _sync_active_coordinators(hass)
                connection.send_result(
                    msg["id"],
                    {
                        "cleared_devices": cleared,
                        "device": await _async_serialize_coordinator(
                            hass, coord.coord_id, coord, movie_cache=movie_cache
                        ),
                        "devices": [
                            await _async_serialize_coordinator(hass, eid, c, movie_cache=movie_cache)
                            for eid, c in coordinators.items()
                        ],
                    },
                )
                return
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
                {
                    "device": await _async_serialize_coordinator(
                        hass, coord.coord_id, coord, movie_cache=movie_cache
                    )
                },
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
            vol.Optional("fit_mode", default="stretch"): vol.In(list(VALID_FIT_MODES)),
            vol.Optional("effect_id"): vol.Any(None, str),
            vol.Optional("params", default={}): dict,
        }
    )
    @websocket_api.async_response
    async def ws_apply_effect(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Start live UDP RT effect or compile/serve-from-cache & upload movie to flash."""
        is_cloud_eff = str(msg.get("effect_id") or "").startswith("cloud_")
        if (msg["target_mode"] == "upload" or is_cloud_eff) and not _require_admin_user(
            connection, msg["id"]
        ):
            return

        domain_data = await _async_ensure_stores_loaded(hass)
        movie_cache: TwinklyMovieCache | None = domain_data.get("movie_cache")
        coord = _resolve_coordinator(hass, msg["entry_id"])
        if not coord:
            connection.send_error(msg["id"], "not_found", "Device not found")
            return

        try:
            fit_mode = normalize_fit_mode(msg.get("fit_mode"), "stretch")
            clean_params = validate_effect_params(
                {**(msg.get("params") or {}), "fit_mode": fit_mode}
            )
            effect_id = msg.get("effect_id")
            cloud_effect = None
            if effect_id and str(effect_id).startswith("cloud_"):
                studio_effs = domain_data["studio_data"].get("cloud_effects") or []
                cloud_effect = next(
                    (
                        e
                        for e in studio_effs
                        if isinstance(e, dict)
                        and str(e.get("id")) == str(effect_id)
                        and e.get("cloud_uuid")
                    ),
                    None,
                )

            movie_id = None
            if cloud_effect is not None:
                target = coord.get_target_coordinator(strict=True)
                try:
                    raw_bytes, frames_count, out_fps, uid = (
                        await _async_get_or_compile_cloud_movie(
                            hass, domain_data, target, cloud_effect, fit_mode
                        )
                    )
                except Exception as cerr:
                    raise RuntimeError(
                        f"Ошибка облачной компиляции Twinkly: {cerr}. Проверьте вход в ☁️ Облако"
                    ) from cerr

                if msg["target_mode"] == "rt":
                    await target.async_start_rt_raw_frames(
                        raw_frames=raw_bytes,
                        frames_count=frames_count,
                        fps=out_fps,
                        label=msg["name"][:32],
                    )
                else:
                    if target.data and target.data.movies:
                        max_cap = int(getattr(target.data.movies, "max_capacity", 0) or 0)
                        avail = int(getattr(target.data.movies, "available_frames", 0) or 0)
                        if max_cap > 0 and frames_count > max_cap:
                            raise ValueError(
                                f"Эффект требует {frames_count} кадров, что превышает полную память контроллера ({max_cap}). Попробуйте режим Live UDP."
                            )
                        if avail > 0 and frames_count > avail:
                            raise ValueError(
                                f"Недостаточно свободной памяти на гирлянде: нужно {frames_count} кадров, свободно {avail}. Удалите старые эффекты или используйте Live UDP."
                            )
                    async with target._cmd_lock:
                        if target.streamer.is_streaming:
                            await target.streamer.stop()
                        gestalt = await target.client.get_gestalt()
                        movie_id = await target.client.upload_movie(
                            name=msg["name"][:32],
                            raw_frames=raw_bytes,
                            frames_number=frames_count,
                            fps=out_fps,
                            leds_per_frame=gestalt.number_of_led,
                            unique_id=uid,
                            activate=True,
                        )
                        target._force_catalog_refresh = True
                    await target.async_request_refresh()
            elif msg["target_mode"] == "rt":
                streamed_media = False
                if effect_id and movie_cache is not None and str(effect_id).startswith("media_"):
                    target = coord.get_target_coordinator(strict=True)
                    gestalt = await target.client.get_gestalt()
                    layout = await target.client.get_layout()
                    lh = compute_layout_hash(layout.coordinates)
                    mac = (gestalt.mac or target.coord_id).lower()
                    cached_match = await hass.async_add_executor_job(
                        movie_cache.find_by_effect, mac, lh, str(effect_id), fit_mode
                    )
                    if cached_match is not None:
                        await target.async_start_rt_raw_frames(
                            raw_frames=cached_match.raw_bytes,
                            frames_count=cached_match.frames_number,
                            fps=cached_match.fps,
                            label=msg["name"][:32],
                        )
                        streamed_media = True
                if not streamed_media:
                    await coord.async_start_rt_effect(
                        preset=msg["preset"],
                        fps=int(msg["fps"]),
                        params=clean_params,
                    )
            else:
                # If an imported media effect already exists in disk cache for this exact layout & fit mode, upload it directly
                uploaded_from_media_cache = False
                if effect_id and movie_cache is not None and str(effect_id).startswith("media_"):
                    target = coord.get_target_coordinator(strict=True)
                    async with target._cmd_lock:
                        gestalt = await target.client.get_gestalt()
                        layout = await target.client.get_layout()
                        lh = compute_layout_hash(layout.coordinates)
                        mac = gestalt.mac or target.coord_id
                        cached_match = await hass.async_add_executor_job(
                            movie_cache.find_by_effect, mac, lh, str(effect_id), fit_mode
                        )
                        if cached_match is not None:
                            if target.streamer.is_streaming:
                                await target.streamer.stop()
                            movie_id = await target.client.upload_movie(
                                name=msg["name"][:32],
                                raw_frames=cached_match.raw_bytes,
                                frames_number=cached_match.frames_number,
                                fps=cached_match.fps,
                                leds_per_frame=gestalt.number_of_led,
                                unique_id=cached_match.unique_id,
                                activate=True,
                            )
                            target._force_catalog_refresh = True
                            uploaded_from_media_cache = True
                    if uploaded_from_media_cache:
                        await target.async_request_refresh()

                if not uploaded_from_media_cache:
                    movie_id = await coord.async_upload_generated_movie(
                        name=msg["name"][:32],
                        preset=msg["preset"],
                        duration_seconds=float(msg["duration"]),
                        fps=int(msg["fps"]),
                        params=clean_params,
                        activate=True,
                        fit_mode=fit_mode,
                        effect_id=effect_id,
                    )

            connection.send_result(
                msg["id"],
                {
                    "movie_id": movie_id,
                    "device": await _async_serialize_coordinator(
                        hass, coord.coord_id, coord, movie_cache=movie_cache
                    ),
                    "cache_stats": await _async_cache_stats(hass, movie_cache),
                },
            )
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/apply_effect")
            connection.send_error(msg["id"], "execution_error", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/precompile_effects",
            vol.Optional("effect_ids"): [str],
            vol.Optional("entry_ids"): [str],
        }
    )
    @websocket_api.async_response
    async def ws_precompile_effects(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Pre-compile effects for all 3 fit modes into the persistent disk cache."""
        if not _require_admin_user(connection, msg["id"]):
            return
        try:
            res = await _async_precompile_effects(
                hass,
                effect_ids=msg.get("effect_ids"),
                entry_ids=msg.get("entry_ids"),
            )
            domain_data = await _async_ensure_stores_loaded(hass)
            movie_cache: TwinklyMovieCache | None = domain_data.get("movie_cache")
            coordinators = _sync_active_coordinators(hass)
            res["devices"] = [
                await _async_serialize_coordinator(hass, eid, c, movie_cache=movie_cache)
                for eid, c in coordinators.items()
            ]
            connection.send_result(msg["id"], res)
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/precompile_effects")
            connection.send_error(msg["id"], "execution_error", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/cloud_sync",
            vol.Optional("email", default=""): str,
            vol.Optional("password", default=""): str,
            vol.Optional("precompile", default=False): bool,
        }
    )
    @websocket_api.async_response
    async def ws_cloud_sync(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Login to Twinkly Cloud (optional) and refresh cloud effects catalog."""
        if not _require_admin_user(connection, msg["id"]):
            return
        try:
            summary = await _async_run_cloud_sync(
                hass,
                email=str(msg.get("email") or ""),
                password=str(msg.get("password") or ""),
                precompile=bool(msg.get("precompile", False)),
            )
            domain_data = await _async_ensure_stores_loaded(hass)
            movie_cache: TwinklyMovieCache | None = domain_data.get("movie_cache")
            connection.send_result(
                msg["id"],
                {
                    "summary": summary,
                    "cloud_status": _serialize_cloud_status(domain_data, is_admin=True),
                    "gallery": _sign_gallery_for_connection(
                        hass, connection, _build_merged_gallery(domain_data)
                    ),
                    "packs": _build_merged_packs(domain_data),
                    "tags": _build_merged_tags(domain_data),
                    "cache_stats": await _async_cache_stats(hass, movie_cache),
                },
            )
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/cloud_sync")
            connection.send_error(msg["id"], "execution_error", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/studio_data",
            vol.Required("action"): str,
            vol.Optional("payload", default={}): dict,
        }
    )
    @websocket_api.async_response
    async def ws_studio_data(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Manage Favorites, Custom Effects, and User Installation Scenes."""
        domain_data = await _async_ensure_stores_loaded(hass)
        studio = domain_data["studio_data"]
        action = msg["action"]
        payload = msg.get("payload", {})
        if action in (
            "toggle_favorite",
            "save_custom_effect",
            "delete_custom_effect",
            "save_scene",
            "delete_scene",
            "clear_cache",
        ) and not _require_admin_user(connection, msg["id"]):
            return

        try:
            if action == "toggle_favorite":
                eid = str(payload.get("effect_id") or "").strip()
                if not eid:
                    raise ValueError("effect_id required")
                favs: list[str] = list(studio.get("favorites") or [])
                if eid in favs:
                    favs.remove(eid)
                    is_now_fav = False
                else:
                    favs.append(eid)
                    is_now_fav = True
                studio["favorites"] = favs
                await _async_save_studio_data(hass)
                # Best-effort two-way favorite sync to Twinkly Cloud
                if eid.startswith("cloud_") and domain_data.get("cloud_auth", {}).get("token"):
                    try:
                        matched_eff = next(
                            (
                                e
                                for e in (studio.get("cloud_effects") or [])
                                if isinstance(e, dict) and str(e.get("id") or "") == eid
                            ),
                            None,
                        )
                        c_uuid = str((matched_eff or {}).get("cloud_uuid") or "")
                        if c_uuid:
                            cloud = TwinklyCloudClient(session=async_get_clientsession(hass))
                            cloud.set_token(domain_data["cloud_auth"]["token"])
                            await cloud.set_effect_favorite(c_uuid, is_now_fav)
                    except Exception:
                        pass
                connection.send_result(msg["id"], {"favorites": favs})
                return

            if action == "save_custom_effect":
                name = str(payload.get("name") or "My Effect").strip()[:32]
                preset = str(payload.get("preset") or "rainbow_wave")
                if preset not in BUILTIN_EFFECT_PRESETS:
                    raise ValueError(f"Unknown preset: {preset}")
                eff_id = f"custom_{uuid.uuid4().hex[:10]}"
                new_eff = {
                    "id": eff_id,
                    "name": name,
                    "category": "Custom",
                    "preset": preset,
                    "tags": ["Art"],
                    "pack_id": None,
                    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                    "compatibility": ["all"],
                    "source": "custom",
                    "preview_url": "",
                    "fps": max(MIN_FPS, min(MAX_FPS, int(payload.get("fps", 24)))),
                    "duration": max(
                        MIN_DURATION, min(MAX_DURATION, float(payload.get("duration", 6.0)))
                    ),
                    "params": validate_effect_params(payload.get("params")),
                    "description": "Пользовательский эффект Twinkly Studio",
                }
                customs: list[dict[str, Any]] = list(studio.get("custom_effects") or [])
                customs.insert(0, new_eff)
                studio["custom_effects"] = customs[:100]
                await _async_save_studio_data(hass)
                connection.send_result(
                    msg["id"],
                    {
                        "effect": new_eff,
                        "gallery": _sign_gallery_for_connection(
                            hass, connection, _build_merged_gallery(domain_data)
                        ),
                    },
                )
                return

            if action == "delete_custom_effect":
                eid = str(payload.get("effect_id") or "")
                customs = [
                    e
                    for e in (studio.get("custom_effects") or [])
                    if str(e.get("id")) != eid
                ]
                studio["custom_effects"] = customs
                await _async_save_studio_data(hass)
                if eid:
                    media_root = Path(hass.config.path(".storage", "twinkly_pro_media"))
                    await hass.async_add_executor_job(
                        _delete_orphan_media_files, media_root, eid
                    )
                    movie_cache = domain_data.get("movie_cache")
                    if movie_cache is not None:
                        await hass.async_add_executor_job(movie_cache.delete_effect, eid)
                connection.send_result(
                    msg["id"],
                    {
                        "gallery": _sign_gallery_for_connection(
                            hass, connection, _build_merged_gallery(domain_data)
                        ),
                        "cache_stats": await _async_cache_stats(
                            hass, domain_data.get("movie_cache")
                        ),
                    },
                )
                return

            if action == "save_scene":
                scenes: list[dict[str, Any]] = list(studio.get("user_scenes") or [])
                if len(scenes) >= _MAX_USER_SCENES:
                    raise ValueError(f"Достигнут лимит сцен ({_MAX_USER_SCENES}/{_MAX_USER_SCENES})")
                sname = str(payload.get("name") or "Сцена").strip()[:32]
                coordinators = _sync_active_coordinators(hass)
                dev_states: list[dict[str, Any]] = []
                for eid, c in coordinators.items():
                    if c.is_music_dongle or not c.data:
                        continue
                    dev_states.append(
                        {
                            "entry_id": eid,
                            "name": c.data.gestalt.device_name,
                            "mode": c.data.mode,
                            "brightness": c.data.brightness.value,
                            "color": {
                                "red": c.data.color.red,
                                "green": c.data.color.green,
                                "blue": c.data.color.blue,
                                "white": c.data.color.white,
                            },
                            "current_movie_id": c.data.movies.current_movie_id,
                        }
                    )
                scene_obj = {
                    "id": f"scene_{uuid.uuid4().hex[:8]}",
                    "name": sname,
                    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                    "devices": dev_states,
                }
                scenes.append(scene_obj)
                studio["user_scenes"] = scenes
                await _async_save_studio_data(hass)
                connection.send_result(
                    msg["id"], {"scene": scene_obj, "scenes": scenes}
                )
                return

            if action == "delete_scene":
                sid = str(payload.get("scene_id") or "")
                scenes = [
                    s
                    for s in (studio.get("user_scenes") or [])
                    if str(s.get("id")) != sid
                ]
                studio["user_scenes"] = scenes
                await _async_save_studio_data(hass)
                connection.send_result(msg["id"], {"scenes": scenes})
                return

            if action in ("apply_scene", "apply_preset_scene"):
                sid = str(payload.get("scene_id") or "")
                res = await _async_apply_scene_by_id(hass, sid)
                movie_cache = domain_data.get("movie_cache")
                coordinators = _sync_active_coordinators(hass)
                res["devices"] = [
                    await _async_serialize_coordinator(hass, eid, c, movie_cache=movie_cache)
                    for eid, c in coordinators.items()
                ]
                connection.send_result(msg["id"], res)
                return

            if action == "clear_cache":
                movie_cache = domain_data.get("movie_cache")
                cleared = (
                    await hass.async_add_executor_job(movie_cache.clear_all)
                    if movie_cache
                    else 0
                )
                coordinators = _sync_active_coordinators(hass)
                connection.send_result(
                    msg["id"],
                    {
                        "cleared": cleared,
                        "cache_stats": await _async_cache_stats(hass, movie_cache),
                        "devices": [
                            await _async_serialize_coordinator(hass, eid, c, movie_cache=movie_cache)
                            for eid, c in coordinators.items()
                        ],
                    },
                )
                return

            connection.send_error(
                msg["id"], "invalid_action", f"Unknown studio_data action: {action}"
            )
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/studio_data")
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

        domain_data = await _async_ensure_stores_loaded(hass)
        movie_cache: TwinklyMovieCache | None = domain_data.get("movie_cache")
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
                {
                    "device": await _async_serialize_coordinator(
                        hass, target.coord_id, target, movie_cache=movie_cache
                    )
                },
            )
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/save_playlist")
            connection.send_error(msg["id"], "execution_error", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/import_media",
            vol.Required("name"): vol.All(str, vol.Length(min=1, max=32)),
            vol.Optional("media_data_url", default=""): str,
            vol.Optional("frames_grid", default=[]): list,
            vol.Optional("fps", default=15): vol.All(
                vol.Coerce(int), vol.Range(min=MIN_FPS, max=30)
            ),
            vol.Optional("tags", default=["Pixelart"]): [str],
            vol.Optional("render_style", default="hd_shader"): vol.In(
                ["hd_shader", "pixel_matrix", "fine_particles"]
            ),
        }
    )
    @websocket_api.async_response
    async def ws_import_media(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        """Import a user GIF/WebP/PNG/JPEG/MP4/WebM effect with 3-mode cached mapping for all garlands."""
        if not _require_admin_user(connection, msg["id"]):
            return

        domain_data = await _async_ensure_stores_loaded(hass)
        movie_cache: TwinklyMovieCache = domain_data["movie_cache"]
        studio = domain_data["studio_data"]

        try:
            eff_id = f"media_{uuid.uuid4().hex[:10]}"
            name = str(msg["name"]).strip()[:32]
            fps = max(MIN_FPS, min(30, int(msg.get("fps", 15))))
            tags = [str(t)[:24] for t in (msg.get("tags") or ["Pixelart"])][:8]
            render_style = str(msg.get("render_style") or "hd_shader")
            preview_url = ""
            video_url = ""

            data_url = str(msg.get("media_data_url") or "")
            if data_url.startswith("data:") and ";base64," in data_url:
                header, b64_part = data_url.split(";base64,", 1)
                mime = header[5:].split(";", 1)[0].strip().lower()
                ext = _ALLOWED_MEDIA_MIME_EXT.get(mime)
                if not ext:
                    raise ValueError(f"Неподдерживаемый формат файла: {mime}")
                if len(b64_part) > _MAX_IMPORT_B64_CHARS:
                    raise ValueError("Файл превышает лимит 6 МБ")
                raw_media = await hass.async_add_executor_job(
                    base64.b64decode, b64_part, None, True
                )
                if len(raw_media) > _MAX_IMPORT_BYTES:
                    raise ValueError(f"Файл превышает лимит 6 МБ ({len(raw_media)} байт)")
                media_dir = Path(hass.config.path(".storage", "twinkly_pro_media"))
                out_path = media_dir / f"{eff_id}{ext}"

                def _write_import() -> None:
                    media_dir.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(raw_media)

                await hass.async_add_executor_job(_write_import)
                served_url = f"{_MEDIA_API_PREFIX}/{eff_id}{ext}"
                if ext in (".mp4", ".webm"):
                    video_url = served_url
                else:
                    preview_url = served_url

            frames_grid = msg.get("frames_grid") or []
            if len(frames_grid) > _MAX_GRID_FRAMES:
                raise ValueError(f"Слишком много кадров (макс. {_MAX_GRID_FRAMES})")
            total_pixels = 0
            for f_idx, grid in enumerate(frames_grid):
                if not isinstance(grid, list) or not (1 <= len(grid) <= _MAX_GRID_DIM):
                    raise ValueError(f"Недопустимая высота сетки на кадре {f_idx} (1..{_MAX_GRID_DIM})")
                row_len = len(grid[0]) if isinstance(grid[0], list) else 0
                if not (1 <= row_len <= _MAX_GRID_DIM):
                    raise ValueError(f"Недопустимая ширина сетки на кадре {f_idx} (1..{_MAX_GRID_DIM})")
                total_pixels += len(grid) * row_len
                if total_pixels > _MAX_GRID_TOTAL_PIXELS:
                    raise ValueError("Сетка анимации превышает лимит памяти")
            compiled_variants = 0
            if frames_grid:
                coordinators = _sync_active_coordinators(hass)
                for coord in coordinators.values():
                    if coord.is_music_dongle or not coord.data or not coord.data.layout.coordinates:
                        continue
                    snap = coord.data
                    mac = (snap.gestalt.mac or coord.coord_id).lower()
                    lh = compute_layout_hash(snap.layout.coordinates)
                    for fm in VALID_FIT_MODES:
                        raw_bytes, frames_cnt, uid = await hass.async_add_executor_job(
                            compile_2d_grid_movie,
                            frames_grid,
                            snap.layout.coordinates,
                            fps,
                            snap.gestalt.bytes_per_led or 3,
                            fm,
                            snap.gestalt.led_profile or "RGB",
                        )
                        ckey = TwinklyMovieCache.make_key(
                            mac=mac,
                            layout_hash=lh,
                            effect_id=eff_id,
                            fit_mode=fm,
                            params_hash="media_grid",
                            fps=fps,
                            duration=max(0.5, frames_cnt / float(fps)),
                            bytes_per_led=snap.gestalt.bytes_per_led or 3,
                            color_profile=snap.gestalt.led_profile or "RGB",
                        )
                        await hass.async_add_executor_job(
                            movie_cache.put,
                            ckey,
                            raw_bytes,
                            frames_cnt,
                            fps,
                            uid,
                            {
                                "mac": mac,
                                "layout_hash": lh,
                                "effect_id": eff_id,
                                "preset": "rainbow_wave",
                                "fit_mode": fm,
                                "params_hash": "media_grid",
                            },
                        )
                        compiled_variants += 1

            new_eff = {
                "id": eff_id,
                "name": name,
                "category": "Imported",
                "preset": "rainbow_wave",
                "tags": tags,
                "pack_id": None,
                "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "compatibility": ["all"],
                "source": "custom",
                "render_style": render_style,
                "preview_res": 160,
                "preview_url": preview_url,
                "video_url": video_url,
                "fps": fps,
                "duration": round(max(1.0, len(frames_grid) / float(fps)), 1) if frames_grid else 6.0,
                "params": {
                    "speed": 1.0,
                    "scale": 1.0,
                    "primary_color": "#ff007f",
                    "secondary_color": "#00e5ff",
                    "tertiary_color": "#7c00ff",
                },
                "description": "Импортированный медиа-эффект с 3 режимами маппинга в кэше",
            }
            customs: list[dict[str, Any]] = list(studio.get("custom_effects") or [])
            customs.insert(0, new_eff)
            studio["custom_effects"] = customs[:200]
            await _async_save_studio_data(hass)

            coordinators = _sync_active_coordinators(hass)
            connection.send_result(
                msg["id"],
                {
                    "effect": new_eff,
                    "compiled_variants": compiled_variants,
                    "gallery": _sign_gallery_for_connection(
                        hass, connection, _build_merged_gallery(domain_data)
                    ),
                    "devices": [
                        await _async_serialize_coordinator(hass, eid, c, movie_cache=movie_cache)
                        for eid, c in coordinators.items()
                    ],
                    "cache_stats": await _async_cache_stats(hass, movie_cache),
                },
            )
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/import_media")
            connection.send_error(msg["id"], "execution_error", str(err))

    @websocket_api.websocket_command(
        {
            vol.Required("type"): "twinkly_pro/configure_group",
            vol.Required("master_entry_id"): str,
            vol.Optional("slave_entry_ids", default=[]): [str],
            vol.Optional("compat_mode", default=0): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=1)
            ),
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

        domain_data = await _async_ensure_stores_loaded(hass)
        movie_cache: TwinklyMovieCache | None = domain_data.get("movie_cache")
        try:
            res = await _async_configure_group_internal(
                hass,
                master_entry_id=str(msg["master_entry_id"]),
                slave_entry_ids=[str(x) for x in msg.get("slave_entry_ids", [])],
                compat_mode=int(msg.get("compat_mode", 0)),
            )
            coordinators = _sync_active_coordinators(hass)
            devices = [
                await _async_serialize_coordinator(hass, entry_id, coord, movie_cache=movie_cache)
                for entry_id, coord in coordinators.items()
            ]
            connection.send_result(msg["id"], {"group": res, "devices": devices})
        except Exception as err:
            _LOGGER.exception("Error in twinkly_pro/configure_group")
            connection.send_error(msg["id"], "execution_error", str(err))
