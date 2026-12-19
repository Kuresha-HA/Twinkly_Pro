"""Persistent disk-backed pre-compiled Twinkly .movie cache (pure Python, LRU evicted)."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

from .models import LedCoordinate
from .movie_encoder import (
    VALID_FIT_MODES,
    compile_procedural_movie,
    compute_layout_hash,
    normalize_fit_mode,
    validate_effect_params,
)

_LOGGER = logging.getLogger(__name__)
DEFAULT_MAX_CACHE_BYTES = 150 * 1024 * 1024  # 150 MB


@dataclass(slots=True)
class CachedMovie:
    """Single pre-compiled binary movie stored in the local disk cache."""

    key: str
    raw_bytes: bytes
    frames_number: int
    fps: int
    unique_id: str
    metadata: dict[str, Any]


class TwinklyMovieCache:
    """Stores pre-compiled Twinkly .movie buffers per (device MAC, layout, effect, fit_mode)."""

    def __init__(
        self,
        cache_dir: str | Path,
        max_bytes: int = DEFAULT_MAX_CACHE_BYTES,
    ) -> None:
        """Initialize the disk cache inside `cache_dir`."""
        self.cache_dir = Path(cache_dir)
        self.max_bytes = max(1024 * 1024, int(max_bytes))
        self._index_path = self.cache_dir / "index.json"
        self._index: dict[str, dict[str, Any]] = {}
        self._loaded = False
        self._lock = threading.RLock()

    def _ensure_dir(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _load_index(self) -> None:
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            if not self._index_path.exists():
                self._index = {}
                return
            try:
                raw = json.loads(self._index_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._index = {
                        str(k): v for k, v in raw.items() if isinstance(v, dict)
                    }
                else:
                    self._index = {}
            except Exception as err:
                _LOGGER.debug("Failed to load Twinkly movie cache index: %s", err)
                self._index = {}

    def _save_index(self) -> None:
        with self._lock:
            self._ensure_dir()
            tmp = self.cache_dir / f"index.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                tmp.write_text(
                    json.dumps(self._index, ensure_ascii=False, indent=0),
                    encoding="utf-8",
                )
                os.replace(tmp, self._index_path)
            except Exception:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                raise

    @staticmethod
    def hash_params(params: dict[str, Any] | None) -> str:
        """Compute a canonical short hash of normalized effect parameters (excluding fit_mode)."""
        clean = validate_effect_params(params)
        clean.pop("fit_mode", None)
        blob = json.dumps(clean, sort_keys=True).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()[:12]

    @staticmethod
    def make_key(
        mac: str,
        layout_hash: str,
        effect_id: str,
        fit_mode: str,
        params_hash: str,
        fps: int,
        duration: float,
        bytes_per_led: int,
        color_profile: str,
    ) -> str:
        """Build deterministic cache key for a compiled movie variant."""
        parts = (
            str(mac or "").lower().strip(),
            str(layout_hash or ""),
            str(effect_id or ""),
            normalize_fit_mode(fit_mode, "stretch"),
            str(params_hash or ""),
            str(int(fps)),
            f"{float(duration):.2f}",
            str(int(bytes_per_led)),
            str(color_profile or "RGB").upper(),
            "v4",
        )
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]

    def _bin_path(self, key: str) -> Path:
        safe_key = "".join(ch for ch in key if ch.isalnum())[:40]
        return self.cache_dir / f"{safe_key}.bin"

    def get(self, key: str) -> CachedMovie | None:
        """Retrieve a cached movie by key, returning None on miss or corruption."""
        with self._lock:
            self._load_index()
            meta = self._index.get(key)
            if not meta:
                return None
            path = self._bin_path(key)
            if not path.exists():
                self._index.pop(key, None)
                self._save_index()
                return None
            try:
                raw_bytes = path.read_bytes()
            except OSError:
                return None
            expected_size = int(meta.get("size", -1))
            if expected_size >= 0 and len(raw_bytes) != expected_size:
                self._remove_entry(key)
                self._save_index()
                return None
            meta["last_used"] = time.time()
            self._save_index()
            return CachedMovie(
                key=key,
                raw_bytes=raw_bytes,
                frames_number=int(meta.get("frames_number", 0)),
                fps=int(meta.get("fps", 20)),
                unique_id=str(meta.get("unique_id", "")),
                metadata=dict(meta),
            )

    def put(
        self,
        key: str,
        raw_bytes: bytes,
        frames_number: int,
        fps: int,
        unique_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> CachedMovie:
        """Atomically store a compiled movie buffer and enforce LRU size budget."""
        with self._lock:
            self._load_index()
            self._ensure_dir()
            path = self._bin_path(key)
            tmp_path = self.cache_dir / f"{path.stem}.{os.getpid()}.{threading.get_ident()}.bin.tmp"
            try:
                tmp_path.write_bytes(raw_bytes)
                os.replace(tmp_path, path)
            except Exception:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise

            now = time.time()
            entry_meta: dict[str, Any] = {
                **(metadata or {}),
                "frames_number": int(frames_number),
                "fps": int(fps),
                "unique_id": str(unique_id),
                "size": len(raw_bytes),
                "created_at": now,
                "last_used": now,
            }
            self._index[key] = entry_meta
            self._evict_if_needed()
            self._save_index()

            return CachedMovie(
                key=key,
                raw_bytes=raw_bytes,
                frames_number=int(frames_number),
                fps=int(fps),
                unique_id=str(unique_id),
                metadata=dict(entry_meta),
            )

    def _remove_entry(self, key: str) -> None:
        self._index.pop(key, None)
        path = self._bin_path(key)
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass

    def _evict_if_needed(self) -> None:
        total = sum(int(m.get("size", 0)) for m in self._index.values())
        if total <= self.max_bytes:
            return
        ordered = sorted(
            self._index.items(),
            key=lambda kv: float(kv[1].get("last_used", 0.0)),
        )
        for key, meta in ordered:
            if total <= self.max_bytes:
                break
            total -= int(meta.get("size", 0))
            self._remove_entry(key)

    def list_cached_effect_keys(
        self, mac: str, layout_hash: str
    ) -> dict[str, list[str]]:
        """Return `{effect_id: sorted([fit_modes...])}` cached for this device & layout."""
        with self._lock:
            self._load_index()
            mac_clean = str(mac or "").lower().strip()
            lh_clean = str(layout_hash or "")
            grouped: dict[str, set[str]] = {}
            for meta in self._index.values():
                if (
                    str(meta.get("mac", "")).lower().strip() == mac_clean
                    and str(meta.get("layout_hash", "")) == lh_clean
                ):
                    eff_id = str(meta.get("effect_id", ""))
                    fm = str(meta.get("fit_mode", ""))
                    if eff_id and fm:
                        grouped.setdefault(eff_id, set()).add(fm)
            return {eff_id: sorted(modes) for eff_id, modes in grouped.items()}

    def find_by_effect(
        self, mac: str, layout_hash: str, effect_id: str, fit_mode: str
    ) -> CachedMovie | None:
        """Find and return a cached movie matching (mac, layout_hash, effect_id, fit_mode)."""
        mac_clean = str(mac or "").lower().strip()
        lh_clean = str(layout_hash or "")
        eff_clean = str(effect_id or "")
        fm_clean = normalize_fit_mode(fit_mode, "stretch")
        with self._lock:
            self._load_index()
            for key, meta in list(self._index.items()):
                if (
                    str(meta.get("mac", "")).lower().strip() == mac_clean
                    and str(meta.get("layout_hash", "")) == lh_clean
                    and str(meta.get("effect_id", "")) == eff_clean
                    and normalize_fit_mode(str(meta.get("fit_mode", "")), "stretch") == fm_clean
                ):
                    return self.get(key)
        return None

    def delete_effect(self, effect_id: str) -> int:
        """Delete all cached movie variants associated with `effect_id`."""
        target_id = str(effect_id or "")
        if not target_id:
            return 0
        with self._lock:
            self._load_index()
            keys = [
                k
                for k, m in self._index.items()
                if str(m.get("effect_id", "")) == target_id
            ]
            for k in keys:
                self._remove_entry(k)
            if keys:
                self._save_index()
            return len(keys)

    def compile_and_cache_all_modes(
        self,
        mac: str,
        coordinates: list[LedCoordinate],
        bytes_per_led: int,
        color_profile: str,
        effect_id: str,
        preset: str,
        fps: int = 20,
        duration: float = 6.0,
        params: dict[str, Any] | None = None,
        fit_modes: tuple[str, ...] = VALID_FIT_MODES,
    ) -> dict[str, CachedMovie]:
        """Ensure an effect is compiled and cached for every requested fit mode."""
        layout_hash = compute_layout_hash(coordinates)
        params_hash = self.hash_params(params)
        results: dict[str, CachedMovie] = {}
        for fm in fit_modes:
            mode = normalize_fit_mode(fm, "stretch")
            key = self.make_key(
                mac=mac,
                layout_hash=layout_hash,
                effect_id=effect_id,
                fit_mode=mode,
                params_hash=params_hash,
                fps=fps,
                duration=duration,
                bytes_per_led=bytes_per_led,
                color_profile=color_profile,
            )
            cached = self.get(key)
            if cached is not None:
                results[mode] = cached
                continue
            raw_bytes, frames_count, uid = compile_procedural_movie(
                preset=preset,
                coordinates=coordinates,
                duration_seconds=duration,
                fps=fps,
                bytes_per_led=bytes_per_led,
                params=params,
                color_profile=color_profile,
                fit_mode=mode,
            )
            results[mode] = self.put(
                key=key,
                raw_bytes=raw_bytes,
                frames_number=frames_count,
                fps=fps,
                unique_id=uid,
                metadata={
                    "mac": str(mac or "").lower().strip(),
                    "layout_hash": layout_hash,
                    "effect_id": str(effect_id),
                    "preset": str(preset),
                    "fit_mode": mode,
                    "params_hash": params_hash,
                },
            )
        return results

    def clear_device(self, mac: str) -> int:
        """Delete all cached entries for a specific device MAC."""
        with self._lock:
            self._load_index()
            target = str(mac or "").lower().strip()
            keys = [
                k
                for k, m in self._index.items()
                if str(m.get("mac", "")).lower().strip() == target
            ]
            for k in keys:
                self._remove_entry(k)
            if keys:
                self._save_index()
            return len(keys)

    def clear_all(self) -> int:
        """Delete every cached movie file."""
        with self._lock:
            self._load_index()
            count = len(self._index)
            for k in list(self._index.keys()):
                self._remove_entry(k)
            self._save_index()
            return count

    def stats(self) -> dict[str, Any]:
        """Return summary statistics about the disk cache."""
        with self._lock:
            self._load_index()
            total_bytes = sum(int(m.get("size", 0)) for m in self._index.values())
            devices = {
                str(m.get("mac", ""))
                for m in self._index.values()
                if m.get("mac")
            }
            return {
                "entries": len(self._index),
                "devices": len(devices),
                "total_bytes": total_bytes,
                "total_mb": round(total_bytes / (1024 * 1024), 2),
                "max_mb": round(self.max_bytes / (1024 * 1024), 1),
            }
