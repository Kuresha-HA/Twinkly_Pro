"""Procedural 2D/3D effect generator, 3-mode aspect mapper, and Twinkly .movie compiler."""

from __future__ import annotations

import colorsys
import hashlib
import json
import math
from typing import Any, Sequence

from .models import LedCoordinate

MIN_FPS = 5
MAX_FPS = 60
MIN_DURATION = 0.5
MAX_DURATION = 30.0
MAX_FRAMES = 600
MAX_CUSTOM_FRAMES_BYTES = 8 * 1024 * 1024  # 8 MB safety budget

VALID_FIT_MODES: tuple[str, ...] = ("cover", "contain", "stretch")

KNOWN_PRESETS: frozenset[str] = frozenset(
    {
        # Original 8
        "rainbow_wave",
        "gradient_flow",
        "plasma_2d",
        "sparkle_twinkle",
        "fire_flame",
        "equalizer_bars",
        "matrix_rain",
        "aurora_borealis",
        # 21 Visual / Gallery / Pack presets
        "snow",
        "snake",
        "bright_twinkle",
        "candy_cane",
        "diagonal_stripes",
        "frozen_ice",
        "glacier_waves",
        "christmas_tree",
        "advent_candles",
        "fireworks",
        "confetti_party",
        "halloween_pumpkin",
        "ghost_wisp",
        "ocean_caustics",
        "lava_lamp",
        "neon_grid",
        "pixel_heart",
        "pixel_arcade",
        "helix_3d",
        "vortex_3d",
        "anniversary_gold",
        # 7 Additional 3rd-party Music / Audio-Reactive presets
        "music_bpm_pulse",
        "music_vu_center",
        "music_frequency_waves",
        "music_bass_ripples",
        "music_psychedelica",
        "music_red_vertigo",
        "music_dancing_bands",
        # 20 Video-observed Twinkly FX shaders (56 total)
        "waves",
        "up_down",
        "horizontal_flag",
        "vertical_flag",
        "eclipse",
        "tartan",
        "pulse",
        "shooting_star",
        "sliding_doors",
        "twister",
        "heart_mirror",
        "lightnings",
        "kaleido_spin",
        "comet",
        "pinwheel",
        "cyclone",
        "hypnosis",
        "checkered_flag",
        "scanner",
        "fine_sparkles",
        # 8 New Music / Audio-Reactive (WLED Sound Reactive & LedFx inspired)
        "music_gravcentric",
        "music_energy_burst",
        "music_scroll_flow",
        "music_wavelength",
        "music_pitch_spectrum",
        "music_bpm_strobe",
        "music_audio_halo",
        "music_waterfall_geq",
        # 8 New 2D Mapped (WLED 2D, Pixelblaze 2D, FastLED inspired)
        "mapped_lissajous",
        "mapped_dna_spiral",
        "mapped_metaballs_2d",
        "mapped_raindrops_2d",
        "mapped_sun_radiation",
        "mapped_julia_fractal",
        "mapped_bouncing_balls",
        "mapped_twinklefox",
        # 8 New True 3D Volumetric (standupmaths/xmastree, Pixelblaze 3D SDF)
        "vol3d_rotating_plane",
        "vol3d_expanding_spheres",
        "vol3d_barber_pole",
        "vol3d_beacon_lighthouse",
        "vol3d_gyro_rings",
        "vol3d_cube_wireframe",
        "vol3d_volumetric_fireworks",
        "vol3d_starfield_warp",
    }
)

# 8x8 Pixel Art sprites (1 = foreground, 2 = highlight/eyes, 0 = background)
_HEART_BITMAP: tuple[str, ...] = (
    "00000000",
    "01100110",
    "11111111",
    "11211111",
    "11111111",
    "01111110",
    "00111100",
    "00011000",
)

_ARCADE_BITMAP: tuple[str, ...] = (
    "00100100",
    "00011000",
    "01111110",
    "11211211",
    "11111111",
    "10111101",
    "10100101",
    "00011000",
)

_PUMPKIN_BITMAP: tuple[str, ...] = (
    "00022000",
    "00020000",
    "01111110",
    "11211211",
    "11111111",
    "12122121",
    "01111110",
    "00111100",
)


def _safe_bounded_float(val: Any, default: float, lo: float, hi: float) -> float:
    """Parse float and clamp to [lo, hi], returning default on invalid or non-finite values."""
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(lo, min(hi, num))


def _normalize_hex(val: Any, default: str) -> str:
    """Normalize color value into canonical #rrggbb hex string."""
    if not isinstance(val, str):
        return default
    clean = val.strip().lstrip("#")
    if len(clean) == 6:
        try:
            int(clean, 16)
            return f"#{clean.lower()}"
        except ValueError:
            pass
    return default


def normalize_fit_mode(fit_mode: Any, default: str = "stretch") -> str:
    """Normalize aspect mapping fit mode to one of 'cover', 'contain', 'stretch'."""
    if isinstance(fit_mode, str):
        clean = fit_mode.strip().lower()
        if clean in VALID_FIT_MODES:
            return clean
    return default if default in VALID_FIT_MODES else "stretch"


def validate_effect_params(params: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and clamp user-supplied effect generator parameters."""
    cfg = params if isinstance(params, dict) else {}
    return {
        "speed": _safe_bounded_float(cfg.get("speed", 1.0), 1.0, 0.1, 5.0),
        "scale": _safe_bounded_float(cfg.get("scale", 1.0), 1.0, 0.1, 5.0),
        "primary_color": _normalize_hex(cfg.get("primary_color"), "#ff007f"),
        "secondary_color": _normalize_hex(cfg.get("secondary_color"), "#00e5ff"),
        "tertiary_color": _normalize_hex(cfg.get("tertiary_color"), "#7c00ff"),
        "fit_mode": normalize_fit_mode(cfg.get("fit_mode"), "stretch"),
    }


def validate_movie_timing(duration_seconds: float, fps: int) -> tuple[float, int, int]:
    """Validate and clamp (duration_seconds, fps, frames_count) for movie compilation."""
    clean_fps = max(
        MIN_FPS, min(MAX_FPS, int(_safe_bounded_float(fps, 20.0, MIN_FPS, MAX_FPS)))
    )
    clean_dur = _safe_bounded_float(duration_seconds, 6.0, MIN_DURATION, MAX_DURATION)
    frames_count = max(10, min(MAX_FRAMES, int(round(clean_dur * clean_fps))))
    return clean_dur, clean_fps, frames_count


def compute_layout_hash(coordinates: list[LedCoordinate]) -> str:
    """Compute a stable SHA-256 prefix identifying a device's physical LED layout."""
    hasher = hashlib.sha256()
    hasher.update(f"{len(coordinates)}:".encode("ascii"))
    for c in coordinates:
        hasher.update(f"{c.x:.4f},{c.y:.4f},{c.z:.4f};".encode("ascii"))
    return hasher.hexdigest()[:16]


def _hsv_to_rgb_bytes(h: float, s: float, v: float, bytes_per_led: int = 3) -> bytes:
    """Convert HSV (0..1) to RGB or RGBW bytes."""
    r_f, g_f, b_f = colorsys.hsv_to_rgb(
        h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v))
    )
    r = max(0, min(255, int(r_f * 255)))
    g = max(0, min(255, int(g_f * 255)))
    b = max(0, min(255, int(b_f * 255)))
    if bytes_per_led == 4:
        w = int(min(r, g, b) * (1.0 - s) * 0.5)
        return bytes((w, r, g, b))
    return bytes((r, g, b))


def _rgb_bytes(r: float, g: float, b: float, bytes_per_led: int = 3, w: float = 0) -> bytes:
    """Clamp RGB(W) floats to bytes (Twinkly RGBW wire order is W, R, G, B)."""
    ri = max(0, min(255, int(r)))
    gi = max(0, min(255, int(g)))
    bi = max(0, min(255, int(b)))
    if bytes_per_led == 4:
        wi = max(0, min(255, int(w)))
        return bytes((wi, ri, gi, bi))
    return bytes((ri, gi, bi))


def _lerp_color(
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    t: float,
    bytes_per_led: int = 3,
) -> bytes:
    """Linearly interpolate between two RGB colors."""
    t_clamped = max(0.0, min(1.0, t))
    r = int(c1[0] + (c2[0] - c1[0]) * t_clamped)
    g = int(c1[1] + (c2[1] - c1[1]) * t_clamped)
    b = int(c1[2] + (c2[2] - c1[2]) * t_clamped)
    if bytes_per_led == 4:
        return bytes((0, r, g, b))
    return bytes((r, g, b))


def _hex_to_rgb(
    hex_str: str, default: tuple[int, int, int] = (255, 0, 128)
) -> tuple[int, int, int]:
    """Parse #RRGGBB hex string to (R, G, B) tuple."""
    clean = hex_str.strip().lstrip("#")
    if len(clean) == 6:
        try:
            return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
        except ValueError:
            pass
    return default


def _normalize_coordinates(
    coordinates: list[LedCoordinate],
) -> list[tuple[float, float, float]]:
    """Normalize LED coordinates so x, y, z are all within [0.0, 1.0] (stretch mode)."""
    if not coordinates:
        return []
    xs = [c.x for c in coordinates]
    ys = [c.y for c in coordinates]
    zs = [c.z for c in coordinates]

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    min_z, max_z = min(zs), max(zs)

    span_x = (max_x - min_x) or 1.0
    span_y = (max_y - min_y) or 1.0
    span_z = (max_z - min_z) or 1.0

    return [
        (
            (c.x - min_x) / span_x,
            (c.y - min_y) / span_y,
            (c.z - min_z) / span_z,
        )
        for c in coordinates
    ]


def map_coordinates(
    coordinates: list[LedCoordinate],
    fit_mode: str = "stretch",
) -> list[tuple[float, float, float, bool]]:
    """Map LED coordinates into effect space `(u, v, w, in_bounds)` using one of 3 fit modes.

    - ``stretch``: fills width & height independently (may stretch/distort aspect ratio).
    - ``cover``: preserves aspect ratio and scales to fill the entire garland (crops edges).
    - ``contain``: preserves aspect ratio inside original bounds, leaving unlit "air" borders.
    """
    if not coordinates:
        return []

    mode = normalize_fit_mode(fit_mode, "stretch")
    xs = [c.x for c in coordinates]
    ys = [c.y for c in coordinates]
    zs = [c.z for c in coordinates]

    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    min_z, max_z = min(zs), max(zs)

    span_x = max_x - min_x
    span_y = max_y - min_y
    span_z = (max_z - min_z) or 1.0
    mid_x = (min_x + max_x) * 0.5
    mid_y = (min_y + max_y) * 0.5

    if mode == "cover":
        s = max(span_x, span_y) or 1.0
        return [
            (
                0.5 + (c.x - mid_x) / s,
                0.5 + (c.y - mid_y) / s,
                (c.z - min_z) / span_z,
                True,
            )
            for c in coordinates
        ]

    if mode == "contain":
        # When both axes have extent, scale by min(span_x, span_y) so the square effect
        # sits centered inside the wider/taller axis leaving dark air borders outside [0, 1].
        if span_x > 1e-6 and span_y > 1e-6:
            s = min(span_x, span_y)
        else:
            s = max(span_x, span_y) or 1.0
        result: list[tuple[float, float, float, bool]] = []
        for c in coordinates:
            u = 0.5 + (c.x - mid_x) / s
            v = 0.5 + (c.y - mid_y) / s
            w = (c.z - min_z) / span_z
            in_bounds = (0.0 <= u <= 1.0) and (0.0 <= v <= 1.0)
            result.append((u, v, w, in_bounds))
        return result

    # Default: stretch
    sx = span_x or 1.0
    sy = span_y or 1.0
    return [
        (
            (c.x - min_x) / sx,
            (c.y - min_y) / sy,
            (c.z - min_z) / span_z,
            True,
        )
        for c in coordinates
    ]


def _rgb_buffer_to_aww(buf: bytearray) -> bytes:
    """Convert an RGB byte buffer into Amber / Warm White / Cold White (AWW) channels."""
    out = bytearray(len(buf))
    for i in range(0, len(buf) - 2, 3):
        r, g, b = buf[i], buf[i + 1], buf[i + 2]
        amber = min(255, int(r * 0.85 + g * 0.20))
        warm_white = min(255, int((r + g + b) / 3.0))
        cold_white = min(255, int(b * 0.85 + g * 0.20))
        out[i] = amber
        out[i + 1] = warm_white
        out[i + 2] = cold_white
    return bytes(out)


def _sample_bitmap(bitmap: tuple[str, ...], nx: float, ny: float) -> int:
    """Sample an 8x8 bitmap flipped vertically so row 0 is at the top (ny=1)."""
    gx = max(0, min(7, int(nx * 8.0)))
    gy = max(0, min(7, int((1.0 - ny) * 8.0)))
    ch = bitmap[gy][gx]
    return int(ch)


def generate_effect_frame(
    preset: str,
    normalized_coords: Sequence[tuple[float, float, float] | tuple[float, float, float, bool]],
    phase: float,
    bytes_per_led: int = 3,
    params: dict[str, Any] | None = None,
    color_profile: str = "RGB",
) -> bytes:
    """Generate a single binary frame for the given effect preset and mapped coordinates.

    Accepts 3-tuples `(nx, ny, nz)` (backward compatible) or 4-tuples `(nx, ny, nz, in_bounds)`.
    Pixels with `in_bounds == False` are emitted as unlit black (empty "air" in `contain` mode).
    """
    cfg = validate_effect_params(params)
    speed = cfg["speed"]
    scale = cfg["scale"]
    primary_rgb = _hex_to_rgb(cfg["primary_color"], (255, 0, 127))
    secondary_rgb = _hex_to_rgb(cfg["secondary_color"], (0, 229, 255))
    tertiary_rgb = _hex_to_rgb(cfg["tertiary_color"], (124, 0, 255))

    t = phase * speed
    tau = 2.0 * math.pi
    buf = bytearray()
    black = bytes(bytes_per_led)

    for idx, coord in enumerate(normalized_coords):
        if len(coord) >= 4:
            nx, ny, nz, in_bounds = coord[0], coord[1], coord[2], bool(coord[3])
        else:
            nx, ny, nz = coord[0], coord[1], coord[2]
            in_bounds = True

        if not in_bounds:
            buf.extend(black)
            continue

        if preset == "rainbow_wave":
            hue = (nx * 0.6 * scale + ny * 0.8 * scale + nz * 0.3 - t) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 0.95, 1.0, bytes_per_led))

        elif preset == "gradient_flow":
            wave = 0.5 + 0.5 * math.sin((ny * 3.5 * scale + nx * 1.5 * scale - t) * tau)
            if wave < 0.5:
                buf.extend(_lerp_color(primary_rgb, secondary_rgb, wave * 2.0, bytes_per_led))
            else:
                buf.extend(_lerp_color(secondary_rgb, tertiary_rgb, (wave - 0.5) * 2.0, bytes_per_led))

        elif preset == "plasma_2d":
            v1 = math.sin((nx * 4.0 * scale + t) * tau)
            v2 = math.sin((ny * 4.0 * scale - t * 0.8) * tau)
            v3 = math.sin(((nx + ny + nz) * 2.5 * scale + t * 0.5) * tau)
            plasma = (v1 + v2 + v3) / 6.0 + 0.5
            hue = (plasma * 0.75 + t * 0.2) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 0.9, 1.0, bytes_per_led))

        elif preset == "sparkle_twinkle":
            seed_hash = ((idx * 2654435761) & 0xFFFFFFFF) / 0xFFFFFFFF
            local_wave = math.sin((t * 1.5 + seed_hash) * tau)
            sparkle = max(0.0, (local_wave - 0.72) / 0.28)
            base = _lerp_color(primary_rgb, (255, 255, 255), sparkle, bytes_per_led)
            factor = 0.22 + 0.78 * sparkle
            buf.extend(
                _rgb_bytes(
                    base[0] * factor,
                    base[1] * factor,
                    base[2] * factor,
                    bytes_per_led,
                    255 * (sparkle**2),
                )
            )

        elif preset == "fire_flame":
            flicker = 0.5 + 0.5 * math.sin((nx * 6.0 + ny * 3.0 - t * 3.0 + (idx % 7) * 0.4) * tau)
            heat = max(0.0, min(1.0, (1.0 - ny * 0.85) + (flicker - 0.5) * 0.35))
            hue = heat * 0.12
            sat = 1.0 - max(0.0, (heat - 0.85) * 3.0)
            val = min(1.0, heat * 1.25)
            buf.extend(_hsv_to_rgb_bytes(hue, sat, val, bytes_per_led))

        elif preset == "equalizer_bars":
            band = int(nx * 7.99)
            band_freq = 1.0 + (band % 4) * 0.5
            band_phase = band * 0.37
            bar_height = 0.2 + 0.75 * (0.5 + 0.5 * math.sin((t * band_freq + band_phase) * tau))
            if ny <= bar_height:
                hue = (0.45 - ny * 0.45) % 1.0
                buf.extend(_hsv_to_rgb_bytes(hue, 0.95, 1.0, bytes_per_led))
            elif abs(ny - bar_height) < 0.06:
                buf.extend(_rgb_bytes(255, 255, 255, bytes_per_led, 255))
            else:
                buf.extend(_rgb_bytes(8, 8, 18, bytes_per_led, 0))

        elif preset == "matrix_rain":
            col = int(nx * 12.0)
            col_offset = ((col * 1597334677) & 0xFFFF) / 0xFFFF
            drop_y = 1.0 - ((t * 1.2 + col_offset) % 1.0)
            dist = (ny - drop_y) % 1.0
            if dist < 0.28:
                intensity = 1.0 - (dist / 0.28)
                head = dist < 0.04
                r = 180 if head else primary_rgb[0] * intensity * 0.2
                g = 255 if head else max(180, primary_rgb[1]) * intensity
                b = 180 if head else primary_rgb[2] * intensity * 0.3
                buf.extend(_rgb_bytes(r, g, b, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(0, 12, 4, bytes_per_led))

        elif preset == "aurora_borealis":
            curtain = math.sin((nx * 2.5 * scale + nz * 1.5 + t * 0.7) * tau)
            band_center = 0.5 + 0.25 * curtain
            dist = abs(ny - band_center)
            glow = max(0.0, 1.0 - dist * 2.6)
            hue = (0.38 + ny * 0.28 + 0.08 * curtain) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 0.88, glow, bytes_per_led))

        elif preset == "snow":
            col = int(nx * 14.0 * scale)
            flake_seed = ((col * 73856093) ^ (int(ny * 20) * 19349663)) & 0xFFFF
            offset = (flake_seed / 0xFFFF)
            fall_y = 1.0 - ((t * (0.55 + (col % 3) * 0.15) + col * 0.19) % 1.0)
            dist = abs(((ny - fall_y + 0.5) % 1.0) - 0.5)
            tw = 0.5 + 0.5 * math.sin((t * 1.8 + offset * 6.0) * tau)
            if dist < 0.08 and tw > 0.35:
                b_val = max(0.0, 1.0 - dist / 0.08)
                buf.extend(_rgb_bytes(230 * b_val, 240 * b_val, 255 * b_val, bytes_per_led, 255 * b_val))
            else:
                buf.extend(_rgb_bytes(6, 12, 28, bytes_per_led, 0))

        elif preset == "snake":
            row = int(ny * 10.0 * scale)
            dir_sign = 1.0 if row % 2 == 0 else -1.0
            pos = (nx * 1.4 - dir_sign * t * 1.1 + row * 0.13) % 1.0
            if pos < 0.42:
                inten = 1.0 - pos / 0.42
                c = secondary_rgb if row % 2 == 0 else primary_rgb
                buf.extend(_rgb_bytes(c[0] * inten, c[1] * inten, c[2] * inten, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(8, 8, 16, bytes_per_led))

        elif preset == "bright_twinkle":
            seed = ((idx * 2246822519) & 0xFFFFFFFF) / 0xFFFFFFFF
            pulse = max(0.0, math.sin((t * 2.2 + seed * 5.0) * tau)) ** 4
            if idx % 3 == 0:
                buf.extend(_lerp_color((10, 10, 18), primary_rgb, pulse, bytes_per_led))
            elif idx % 3 == 1:
                buf.extend(_lerp_color((10, 10, 18), (255, 250, 230), pulse, bytes_per_led))
            else:
                buf.extend(_lerp_color((10, 10, 18), secondary_rgb, pulse, bytes_per_led))

        elif preset == "candy_cane":
            stripe = ((nx * 3.0 * scale + ny * 3.0 * scale - t * 0.9) % 1.0)
            if stripe < 0.45:
                buf.extend(_rgb_bytes(235, 20, 30, bytes_per_led))
            elif stripe < 0.50 or stripe > 0.95:
                buf.extend(_rgb_bytes(190, 160, 160, bytes_per_led, 80))
            else:
                buf.extend(_rgb_bytes(255, 245, 240, bytes_per_led, 220))

        elif preset == "diagonal_stripes":
            pos = ((nx + ny) * 3.5 * scale - t * 0.8) % 1.0
            if pos < 0.33:
                buf.extend(_rgb_bytes(*primary_rgb, bytes_per_led))
            elif pos < 0.66:
                buf.extend(_rgb_bytes(*secondary_rgb, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(*tertiary_rgb, bytes_per_led))

        elif preset == "frozen_ice":
            w1 = 0.5 + 0.5 * math.sin((nx * 3.0 * scale + ny * 2.0 + t * 0.5) * tau)
            w2 = 0.5 + 0.5 * math.cos((nx * 2.0 - ny * 4.0 * scale - t * 0.7) * tau)
            shimmer = ((idx * 1597334677) & 0xFFFF) / 0xFFFF
            spark = max(0.0, math.sin((t * 1.4 + shimmer * 8.0) * tau) - 0.75) * 4.0
            base = _lerp_color((8, 35, 110), (70, 210, 255), (w1 + w2) * 0.5, bytes_per_led)
            buf.extend(
                _rgb_bytes(
                    base[0] + (255 - base[0]) * spark,
                    base[1] + (255 - base[1]) * spark,
                    base[2] + (255 - base[2]) * spark,
                    bytes_per_led,
                    200 * spark,
                )
            )

        elif preset == "glacier_waves":
            wave = 0.5 + 0.5 * math.sin((ny * 2.8 * scale + 0.4 * math.sin(nx * 5.0 + t) - t * 0.6) * tau)
            if wave < 0.5:
                buf.extend(_lerp_color((5, 22, 65), (0, 145, 220), wave * 2.0, bytes_per_led))
            else:
                buf.extend(_lerp_color((0, 145, 220), (200, 248, 255), (wave - 0.5) * 2.0, bytes_per_led))

        elif preset == "christmas_tree":
            # Green canopy base with twinkling red/gold/blue ornaments
            seed = ((idx * 2654435761) & 0xFFFF) / 0xFFFF
            if ny > 0.90:
                buf.extend(_rgb_bytes(255, 215, 70, bytes_per_led, 120))
            elif seed > 0.80:
                tw = 0.4 + 0.6 * (0.5 + 0.5 * math.sin((t * 1.6 + seed * 10.0) * tau))
                c = ((255, 30, 30), (255, 200, 30), (50, 150, 255))[idx % 3]
                buf.extend(_rgb_bytes(c[0] * tw, c[1] * tw, c[2] * tw, bytes_per_led))
            else:
                shade = 0.45 + 0.55 * (1.0 - ny * 0.4)
                buf.extend(_rgb_bytes(10 * shade, 150 * shade, 35 * shade, bytes_per_led))

        elif preset == "advent_candles":
            # 4 glowing vertical candle flames swaying gently
            candle_x = (0.15, 0.38, 0.62, 0.85)
            best = 0.0
            for ci, cx in enumerate(candle_x):
                sway = 0.02 * math.sin((t * 2.5 + ci * 0.9) * tau)
                d_x = abs(nx - (cx + sway))
                flick = 0.5 + 0.5 * math.sin((t * 4.0 + ci * 1.7) * tau)
                if ny < 0.55 and d_x < 0.07:
                    best = max(best, 0.45)
                elif 0.55 <= ny <= 0.88:
                    d_y = (ny - 0.68) / (0.14 + flick * 0.05)
                    flame = max(0.0, 1.0 - math.sqrt((d_x / 0.055) ** 2 + d_y**2))
                    best = max(best, flame)
            if best > 0.7:
                buf.extend(_rgb_bytes(255, 235, 160, bytes_per_led, 180))
            elif best > 0.3:
                buf.extend(_rgb_bytes(255, 145 * best, 20, bytes_per_led, 30))
            else:
                buf.extend(_rgb_bytes(18, 6, 4, bytes_per_led))

        elif preset == "fireworks":
            best_r = 0.0
            best_g = 0.0
            best_b = 0.0
            for bi in range(3):
                lt = (t * 0.8 + bi * 0.333) % 1.0
                cx = 0.2 + bi * 0.3
                cy = 0.3 + 0.45 * ((bi * 7 + 3) % 5) / 4.0
                if lt < 0.25:
                    # rising trail
                    ry = lt / 0.25 * cy
                    d = math.hypot(nx - cx, ny - ry)
                    if d < 0.07:
                        best_r = best_g = best_b = 255.0
                else:
                    prog = (lt - 0.25) / 0.75
                    radius = prog * 0.42
                    d = abs(math.hypot(nx - cx, ny - cy) - radius)
                    if d < 0.065:
                        fade = (1.0 - prog) * (1.0 - d / 0.065)
                        col = _hsv_to_rgb_bytes((bi * 0.31 + t * 0.2) % 1.0, 0.95, fade, 3)
                        best_r = max(best_r, col[0])
                        best_g = max(best_g, col[1])
                        best_b = max(best_b, col[2])
            buf.extend(_rgb_bytes(best_r, best_g, best_b, bytes_per_led))

        elif preset == "confetti_party":
            seed = ((idx * 2654435761) & 0xFFFF) / 0xFFFF
            pop = max(0.0, math.sin((t * 2.4 + seed * 12.0) * tau))
            if pop > 0.55:
                hue = (seed * 3.0 + t * 0.3) % 1.0
                buf.extend(_hsv_to_rgb_bytes(hue, 0.92, (pop - 0.55) / 0.45, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(14, 10, 26, bytes_per_led))

        elif preset == "halloween_pumpkin":
            val = _sample_bitmap(_PUMPKIN_BITMAP, nx, ny)
            flick = 0.75 + 0.25 * math.sin((t * 3.2 + nx * 2.0) * tau)
            if val == 2:
                buf.extend(_rgb_bytes(255 * flick, 220 * flick, 35, bytes_per_led))
            elif val == 1:
                buf.extend(_rgb_bytes(255 * flick, 90 * flick, 8, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(24, 6, 40, bytes_per_led))

        elif preset == "ghost_wisp":
            gx = 0.5 + 0.32 * math.sin(t * tau)
            gy = 0.5 + 0.25 * math.sin(t * 2.0 * tau)
            d1 = math.hypot(nx - gx, ny - gy)
            d2 = math.hypot(nx - (1.0 - gx), ny - (1.0 - gy))
            g1 = max(0.0, 1.0 - d1 * 3.0)
            g2 = max(0.0, 1.0 - d2 * 3.2)
            glow = max(g1, g2)
            buf.extend(_lerp_color((18, 6, 36), (160, 255, 220), glow, bytes_per_led))

        elif preset == "ocean_caustics":
            v = (
                math.sin((nx * 3.5 * scale + t) * tau)
                + math.sin((ny * 3.5 * scale - t * 0.7) * tau)
                + math.sin(((nx - ny) * 2.5 * scale + t * 0.5) * tau)
            ) / 3.0
            k = max(0.0, v) ** 1.5
            buf.extend(_lerp_color((0, 35, 95), (90, 245, 255), k, bytes_per_led))

        elif preset == "lava_lamp":
            b1 = 0.09 / (math.hypot(nx - (0.35 + 0.2 * math.sin(t * tau)), ny - (0.5 + 0.35 * math.cos(t * tau))) + 0.08)
            b2 = 0.09 / (math.hypot(nx - (0.65 + 0.2 * math.cos(t * 0.7 * tau)), ny - (0.5 + 0.35 * math.sin(t * 0.9 * tau))) + 0.08)
            val = max(0.0, min(1.0, (b1 + b2 - 0.9) * 1.4))
            buf.extend(_lerp_color(tertiary_rgb, primary_rgb, val, bytes_per_led))

        elif preset == "neon_grid":
            gx = abs(((nx * 6.0 * scale + t * 0.4) % 1.0) - 0.5)
            gy = abs(((ny * 6.0 * scale - t * 0.6) % 1.0) - 0.5)
            line = (gx < 0.09) or (gy < 0.09)
            if line:
                buf.extend(_lerp_color(primary_rgb, secondary_rgb, ny, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(10, 6, 26, bytes_per_led))

        elif preset == "pixel_heart":
            val = _sample_bitmap(_HEART_BITMAP, nx, ny)
            beat = 0.72 + 0.28 * max(0.0, math.sin(t * 2.0 * tau))
            if val == 2:
                buf.extend(_rgb_bytes(255, 220, 235, bytes_per_led, 150))
            elif val == 1:
                buf.extend(_rgb_bytes(primary_rgb[0] * beat, primary_rgb[1] * beat, primary_rgb[2] * beat, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(14, 4, 20, bytes_per_led))

        elif preset == "pixel_arcade":
            val = _sample_bitmap(_ARCADE_BITMAP, nx, ny)
            if val == 2:
                buf.extend(_rgb_bytes(255, 255, 60, bytes_per_led))
            elif val == 1:
                hue = (t * 0.5 + ny * 0.3) % 1.0
                buf.extend(_hsv_to_rgb_bytes(hue, 0.95, 1.0, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(6, 8, 22, bytes_per_led))

        elif preset == "helix_3d":
            angle = ny * 3.0 * scale * tau + t * tau
            h1 = abs(nx - (0.5 + 0.36 * math.sin(angle)))
            h2 = abs(nx - (0.5 + 0.36 * math.sin(angle + math.pi)))
            g1 = max(0.0, 1.0 - h1 * 7.0)
            g2 = max(0.0, 1.0 - h2 * 7.0)
            buf.extend(
                _rgb_bytes(
                    primary_rgb[0] * g1 + secondary_rgb[0] * g2,
                    primary_rgb[1] * g1 + secondary_rgb[1] * g2,
                    primary_rgb[2] * g1 + secondary_rgb[2] * g2,
                    bytes_per_led,
                )
            )

        elif preset == "vortex_3d":
            dx = nx - 0.5
            dy = ny - 0.5
            dist = math.hypot(dx, dy)
            ang = math.atan2(dy, dx) / tau
            hue = (ang + dist * 2.2 * scale - t) % 1.0
            val = 0.35 + 0.65 * (0.5 + 0.5 * math.sin((dist * 6.0 - t * 2.0) * tau))
            buf.extend(_hsv_to_rgb_bytes(hue, 0.95, val, bytes_per_led))

        elif preset == "anniversary_gold":
            seed = ((idx * 2654435761) & 0xFFFF) / 0xFFFF
            shimmer = 0.5 + 0.5 * math.sin((t * 1.4 + ny * 2.0 + seed * 4.0) * tau)
            spark = max(0.0, (shimmer - 0.82) / 0.18)
            base = _lerp_color((140, 82, 10), (255, 212, 85), shimmer, bytes_per_led)
            buf.extend(
                _rgb_bytes(
                    base[0] + (255 - base[0]) * spark,
                    base[1] + (255 - base[1]) * spark,
                    base[2] + (255 - base[2]) * spark,
                    bytes_per_led,
                    220 * spark,
                )
            )

        # ---- 7 Additional 3rd-party Music / Audio-Reactive Presets ----
        elif preset == "music_bpm_pulse":
            beat = max(0.0, math.sin(t * 2.0 * tau)) ** 2
            hue = (math.floor(t * 2.0) * 0.19 + ny * 0.12) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 0.95, 0.18 + 0.82 * beat, bytes_per_led))

        elif preset == "music_vu_center":
            amp = 0.18 + 0.78 * (0.5 + 0.5 * math.sin(t * 2.6 * tau)) * (0.65 + 0.35 * math.cos(t * 1.1 * tau))
            dist = abs(nx - 0.5) * 2.0
            if dist <= amp:
                hue = (0.35 - dist * 0.35) % 1.0
                buf.extend(_hsv_to_rgb_bytes(hue, 0.95, 1.0, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(8, 10, 22, bytes_per_led))

        elif preset == "music_frequency_waves":
            w1 = 0.5 + 0.35 * math.sin((nx * 3.0 * scale + t * 2.0) * tau)
            w2 = 0.5 + 0.25 * math.sin((nx * 5.0 * scale - t * 2.8) * tau)
            d1 = max(0.0, 1.0 - abs(ny - w1) * 6.5)
            d2 = max(0.0, 1.0 - abs(ny - w2) * 6.5)
            buf.extend(
                _rgb_bytes(
                    secondary_rgb[0] * d1 + primary_rgb[0] * d2,
                    secondary_rgb[1] * d1 + primary_rgb[1] * d2,
                    secondary_rgb[2] * d1 + primary_rgb[2] * d2,
                    bytes_per_led,
                )
            )

        elif preset == "music_bass_ripples":
            dist = math.hypot(nx - 0.5, ny - 0.5) * 2.0
            ring = 0.5 + 0.5 * math.sin((dist * 3.2 * scale - t * 2.4) * tau)
            buf.extend(_hsv_to_rgb_bytes((dist * 0.4 + t * 0.5) % 1.0, 0.94, ring**1.8, bytes_per_led))

        elif preset == "music_psychedelica":
            v = math.sin((nx * 5.0 * scale + t * 1.8) * tau) * math.cos((ny * 5.0 * scale - t * 1.4) * tau)
            hue = (v * 0.5 + 0.5 + t * 0.7) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 1.0, 0.35 + 0.65 * abs(v), bytes_per_led))

        elif preset == "music_red_vertigo":
            spin = ((nx - 0.5) * math.cos(t * tau) + (ny - 0.5) * math.sin(t * tau))
            stripe = 0.5 + 0.5 * math.sin((spin * 10.0 * scale - t * 2.0) * tau)
            if stripe > 0.55:
                buf.extend(_rgb_bytes(255, 18, 28, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(240 * stripe, 240 * stripe, 245 * stripe, bytes_per_led, 120 * stripe))

        elif preset == "music_dancing_bands":
            band = int(ny * 6.0)
            shift = 0.3 * math.sin((t * (1.2 + band * 0.2) + band * 0.6) * tau)
            wave = 0.5 + 0.5 * math.sin(((nx + shift) * 2.5 * scale) * tau)
            hue = (band * 0.16 + t * 0.35) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 0.92, wave**1.6, bytes_per_led))

        # ---- 20 Video-observed Twinkly FX shaders ----
        elif preset == "waves":
            w1 = 0.5 + 0.22 * math.sin((nx * 2.0 * scale + t) * tau)
            w2 = 0.5 + 0.22 * math.sin((nx * 3.0 * scale - t * 1.3 + 0.4) * tau)
            u = max(0.0, min(1.0, (ny - w1 + 0.5) * 0.7 + (ny - w2 + 0.5) * 0.3))
            if u < 0.5:
                buf.extend(_lerp_color(tertiary_rgb, primary_rgb, u * 2.0, bytes_per_led))
            else:
                buf.extend(_lerp_color(primary_rgb, secondary_rgb, (u - 0.5) * 2.0, bytes_per_led))

        elif preset == "up_down":
            sweep = 0.5 + 0.5 * math.sin(t * tau)
            pos = (ny + sweep) % 1.0
            if pos < 0.5:
                buf.extend(_lerp_color(primary_rgb, secondary_rgb, pos * 2.0, bytes_per_led))
            else:
                buf.extend(_lerp_color(secondary_rgb, tertiary_rgb, (pos - 0.5) * 2.0, bytes_per_led))

        elif preset == "horizontal_flag":
            ripple = 0.85 + 0.15 * math.sin((nx * 3.0 * scale - t * 1.5) * tau)
            ny_r = max(0.0, min(0.999, ny + 0.04 * math.sin((nx * 3.0 * scale - t * 1.5) * tau)))
            base = primary_rgb if ny_r > 0.66 else (secondary_rgb if ny_r > 0.33 else tertiary_rgb)
            buf.extend(_rgb_bytes(base[0] * ripple, base[1] * ripple, base[2] * ripple, bytes_per_led))

        elif preset == "vertical_flag":
            ripple = 0.85 + 0.15 * math.sin((ny * 3.0 * scale - t * 1.5) * tau)
            nx_r = max(0.0, min(0.999, nx + 0.04 * math.sin((ny * 3.0 * scale - t * 1.5) * tau)))
            base = primary_rgb if nx_r < 0.33 else (secondary_rgb if nx_r < 0.66 else tertiary_rgb)
            buf.extend(_rgb_bytes(base[0] * ripple, base[1] * ripple, base[2] * ripple, bytes_per_led))

        elif preset == "eclipse":
            dist = math.hypot(nx - 0.5, ny - 0.5)
            ring_r = 0.28 + 0.05 * math.sin(t * tau)
            if dist < ring_r - 0.04:
                buf.extend(_rgb_bytes(tertiary_rgb[0] * 0.25, tertiary_rgb[1] * 0.25, tertiary_rgb[2] * 0.25, bytes_per_led))
            else:
                corona = max(0.0, 1.0 - abs(dist - ring_r) * 4.5)
                ang = math.atan2(ny - 0.5, nx - 0.5) / tau
                flare = 0.75 + 0.25 * math.sin((ang * 6.0 + t * 2.0) * tau)
                c = _lerp_color(secondary_rgb, primary_rgb, max(0.0, min(1.0, (dist - ring_r) * 3.0)), 3)
                k = corona * flare
                buf.extend(_rgb_bytes(c[0] * k, c[1] * k, c[2] * k, bytes_per_led))

        elif preset == "tartan":
            gx = ((nx * 4.0 * scale - t * 0.25) % 1.0)
            gy = ((ny * 4.0 * scale + t * 0.25) % 1.0)
            vx = 1.0 if gx < 0.22 else (0.5 if gx < 0.5 else 0.0)
            vy = 1.0 if gy < 0.22 else (0.5 if gy < 0.5 else 0.0)
            if abs(gx - 0.75) < 0.05 or abs(gy - 0.75) < 0.05:
                buf.extend(_rgb_bytes(*tertiary_rgb, bytes_per_led))
            elif vx + vy >= 1.5:
                buf.extend(_rgb_bytes(*primary_rgb, bytes_per_led))
            elif vx + vy >= 0.8:
                buf.extend(_lerp_color(primary_rgb, secondary_rgb, 0.5, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(secondary_rgb[0] * 0.45, secondary_rgb[1] * 0.45, secondary_rgb[2] * 0.45, bytes_per_led))

        elif preset == "pulse":
            breath = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(t * tau))
            mix = 0.5 + 0.5 * math.sin((nx + ny + t * 0.5) * tau)
            base = _lerp_color(primary_rgb, secondary_rgb, mix, 3)
            buf.extend(_rgb_bytes(base[0] * breath, base[1] * breath, base[2] * breath, bytes_per_led))

        elif preset == "shooting_star":
            best_r = 0.0
            best_g = 0.0
            best_b = 0.0
            for si in range(3):
                prog = (t * (0.9 + si * 0.25) + si * 0.37) % 1.4
                sx = prog - 0.1
                sy = 0.9 - prog * 0.65 - si * 0.18
                dx = nx - sx
                dy = ny - sy
                along = dx * 0.8 - dy * 0.6
                perp = abs(dx * 0.6 + dy * 0.8)
                if -0.35 <= along <= 0.05 and perp < 0.045:
                    k = (1.0 - max(0.0, -along) / 0.35) * (1.0 - perp / 0.045)
                    c = primary_rgb if si % 2 == 0 else secondary_rgb
                    best_r = max(best_r, (255 if along > -0.04 else c[0]) * k)
                    best_g = max(best_g, (255 if along > -0.04 else c[1]) * k)
                    best_b = max(best_b, (255 if along > -0.04 else c[2]) * k)
            buf.extend(_rgb_bytes(best_r + 6, best_g + 8, best_b + 20, bytes_per_led))

        elif preset == "sliding_doors":
            open_w = 0.45 * (0.5 + 0.5 * math.sin(t * tau))
            d_center = abs(nx - 0.5)
            if d_center < open_w:
                k = max(0.0, 1.0 - d_center / max(0.01, open_w))
                buf.extend(_lerp_color(secondary_rgb, primary_rgb, k, bytes_per_led))
            elif abs(d_center - open_w) < 0.05:
                buf.extend(_rgb_bytes(255, 255, 255, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(tertiary_rgb[0] * 0.35, tertiary_rgb[1] * 0.35, tertiary_rgb[2] * 0.35, bytes_per_led))

        elif preset == "twister":
            dx = nx - 0.5
            dy = ny - 0.5
            dist = math.hypot(dx, dy)
            ang = math.atan2(dy, dx) / tau
            band = (ang * 3.0 + dist * 2.5 * scale - t * 1.4) % 1.0
            if band < 0.33:
                buf.extend(_rgb_bytes(*primary_rgb, bytes_per_led))
            elif band < 0.66:
                buf.extend(_rgb_bytes(*secondary_rgb, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(*tertiary_rgb, bytes_per_led))

        elif preset == "heart_mirror":
            x = (nx - 0.5) * 2.6
            y = (ny - 0.45) * 2.6
            beat = 1.0 + 0.14 * max(0.0, math.sin(t * 2.0 * tau))
            xs = x / beat
            ys = y / beat
            f = (xs * xs + ys * ys - 1.0) ** 3 - xs * xs * ys * ys * ys
            if f <= 0.0:
                glow = max(0.0, min(1.0, 1.0 + f * 0.8))
                buf.extend(_lerp_color(primary_rgb, secondary_rgb, glow, bytes_per_led))
            else:
                ring = max(0.0, 1.0 - f * 1.8)
                buf.extend(_lerp_color(tertiary_rgb, primary_rgb, ring * 0.5, bytes_per_led))

        elif preset == "lightnings":
            bolt_slot = int(t * 4.0)
            phase_in = (t * 4.0) % 1.0
            flash = max(0.0, 1.0 - phase_in * 4.0)
            bolt_x = 0.2 + ((bolt_slot * 197) % 60) / 100.0
            jag = 0.08 * math.sin((ny * 10.0 + bolt_slot * 1.7) * math.pi)
            d = abs(nx - (bolt_x + jag))
            if flash > 0.1 and d < 0.045:
                k = flash * (1.0 - d / 0.045)
                buf.extend(_rgb_bytes(235 * k, 245 * k, 255 * k, bytes_per_led))
            else:
                sky = 0.15 + 0.45 * flash * max(0.0, 1.0 - d * 2.0)
                buf.extend(_rgb_bytes(tertiary_rgb[0] * sky + 12, tertiary_rgb[1] * sky + 8, tertiary_rgb[2] * sky + 28, bytes_per_led))

        elif preset == "kaleido_spin":
            dx = nx - 0.5
            dy = ny - 0.5
            dist = math.hypot(dx, dy)
            ang = math.atan2(dy, dx)
            fold = abs(((ang + t * tau) % (math.pi / 3.0)) - (math.pi / 6.0))
            v = 0.5 + 0.5 * math.sin((dist * 6.0 * scale - t * 2.0 + fold * 4.0) * tau)
            hue = (fold * 1.2 + dist * 0.8 + t * 0.4) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 0.94, 0.25 + 0.75 * v, bytes_per_led))

        elif preset == "comet":
            ang = t * tau
            cx = 0.5 + 0.35 * math.cos(ang)
            cy = 0.5 + 0.35 * math.sin(ang)
            best = 0.0
            for k in range(10):
                ka = ang - k * 0.14
                tx = 0.5 + 0.35 * math.cos(ka)
                ty = 0.5 + 0.35 * math.sin(ka)
                d = math.hypot(nx - tx, ny - ty)
                r = max(0.0, 1.0 - d / (0.14 - k * 0.008)) * (1.0 - k / 10.0)
                if r > best:
                    best = r
            c = _lerp_color(tertiary_rgb, primary_rgb, best, 3)
            buf.extend(_lerp_color(c, (255, 255, 255), best**3, bytes_per_led))

        elif preset == "pinwheel":
            dx = nx - 0.5
            dy = ny - 0.5
            ang = math.atan2(dy, dx) / tau
            blades = (ang * 6.0 - t * 1.5) % 1.0
            hue = (int(blades * 6.0) / 6.0 + t * 0.1) % 1.0
            edge = 0.55 + 0.45 * math.sin(blades * tau)
            buf.extend(_hsv_to_rgb_bytes(hue, 0.94, max(0.15, edge), bytes_per_led))

        elif preset == "cyclone":
            dx = nx - 0.5
            dy = ny - 0.5
            dist = math.hypot(dx, dy)
            ang = math.atan2(dy, dx) / tau
            arm = 0.5 + 0.5 * math.sin((ang * 2.0 + dist * 4.5 * scale - t * 2.0) * tau)
            fade = max(0.0, 1.0 - dist * 1.35)
            buf.extend(_hsv_to_rgb_bytes((dist * 0.6 + t * 0.35) % 1.0, 0.95, (arm**1.8) * fade + 0.08, bytes_per_led))

        elif preset == "hypnosis":
            dist = math.hypot(nx - 0.5, ny - 0.5) * 2.0
            ring = math.sin((dist * 5.0 * scale - t * 2.2) * tau)
            if ring > 0.0:
                buf.extend(_lerp_color(primary_rgb, secondary_rgb, ring, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(tertiary_rgb[0] * 0.2, tertiary_rgb[1] * 0.2, tertiary_rgb[2] * 0.2, bytes_per_led))

        elif preset == "checkered_flag":
            cx = int((nx + 0.04 * math.sin((ny * 3.0 + t) * tau)) * 6.0 * scale + t * 0.6)
            cy = int((ny + 0.04 * math.cos((nx * 3.0 - t) * tau)) * 6.0 * scale)
            if (cx + cy) % 2 == 0:
                buf.extend(_rgb_bytes(*primary_rgb, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(*secondary_rgb, bytes_per_led))

        elif preset == "scanner":
            sx = 0.5 + 0.44 * math.sin(t * 1.5 * tau)
            d = abs(nx - sx)
            beam = max(0.0, 1.0 - d * 5.5)
            buf.extend(
                _rgb_bytes(
                    primary_rgb[0] * beam + tertiary_rgb[0] * 0.25,
                    primary_rgb[1] * beam + tertiary_rgb[1] * 0.25,
                    primary_rgb[2] * beam + tertiary_rgb[2] * 0.25,
                    bytes_per_led,
                )
            )

        elif preset == "fine_sparkles":
            # Fine pinpoint LED sparkles scattered sparsely across a deep night background
            seed_a = ((idx * 2654435761) & 0xFFFFFFFF) / 0xFFFFFFFF
            seed_b = ((idx * 1597334677) & 0xFFFFFFFF) / 0xFFFFFFFF
            tw = math.sin((t * (1.2 + seed_b * 1.8) + seed_a * 10.0) * tau)
            spark = max(0.0, (tw - 0.80) / 0.20) ** 2
            c = primary_rgb if idx % 3 == 0 else (secondary_rgb if idx % 3 == 1 else tertiary_rgb)
            buf.extend(
                _rgb_bytes(
                    c[0] * spark + 4,
                    c[1] * spark + 4,
                    c[2] * spark + 10,
                    bytes_per_led,
                    255 * spark,
                )
            )

        # -----------------------------------------------------------------
        # 8 New Music / Audio-Reactive Shaders (WLED SR & LedFx inspired)
        # -----------------------------------------------------------------
        elif preset == "music_gravcentric":
            vol = 0.2 + 0.72 * (
                0.55 * (0.5 + 0.5 * math.sin(t * 2.4 * tau))
                + 0.45 * (0.5 + 0.5 * math.cos(t * 3.7 * tau + 0.8))
            )
            peak = min(0.98, vol + 0.14 * abs(math.sin(t * 1.2 * tau)))
            d = abs(ny - 0.5) * 2.0
            if d <= vol:
                hue = (d * 0.55 + t * 0.35 + nx * 0.12) % 1.0
                buf.extend(_hsv_to_rgb_bytes(hue, 0.96, 1.0 - d * 0.25, bytes_per_led))
            elif abs(d - peak) < 0.08:
                buf.extend(_rgb_bytes(255, 255, 255, bytes_per_led, 220))
            else:
                buf.extend(_rgb_bytes(6, 6, 18, bytes_per_led))

        elif preset == "music_energy_burst":
            bass = 0.25 + 0.7 * (max(0.0, math.sin(t * 2.0 * tau)) ** 2)
            mid = 0.2 + 0.65 * (0.5 + 0.5 * math.sin(t * 3.1 * tau + 1.2))
            high = 0.15 + 0.6 * (0.5 + 0.5 * math.cos(t * 4.5 * tau))
            dc = abs(nx - 0.5) * 2.0
            dv = abs(ny - 0.5) * 2.0
            r_ch = primary_rgb[0] * max(0.0, 1.0 - dc / max(0.05, bass))
            g_ch = secondary_rgb[1] * max(0.0, 1.0 - dv / max(0.05, mid))
            b_ch = tertiary_rgb[2] * max(0.0, 1.0 - math.hypot(dc, dv) / max(0.08, high * 1.4))
            buf.extend(_rgb_bytes(r_ch + g_ch * 0.35, r_ch * 0.25 + g_ch + b_ch * 0.4, b_ch + r_ch * 0.3 + g_ch * 0.25, bytes_per_led))

        elif preset == "music_scroll_flow":
            dc = math.hypot(nx - 0.5, ny - 0.5) * 2.0
            beat_wave = math.sin((dc * 2.6 * scale - t * 2.8) * tau)
            bass_env = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 2.0 * tau - dc * 2.0))
            v = (0.5 + 0.5 * beat_wave) * bass_env
            if v > 0.5:
                buf.extend(_lerp_color(secondary_rgb, primary_rgb, (v - 0.5) * 2.0, bytes_per_led))
            else:
                buf.extend(_lerp_color(tertiary_rgb, secondary_rgb, v * 2.0, bytes_per_led))

        elif preset == "music_wavelength":
            f_bass = math.sin((nx * 2.0 * scale - t * 2.2) * tau)
            f_mid = math.sin((nx * 4.5 * scale + t * 3.1) * tau)
            f_high = math.cos((nx * 7.0 * scale - t * 4.0) * tau)
            wave_y = 0.5 + 0.22 * f_bass + 0.14 * f_mid + 0.08 * f_high
            glow = max(0.0, 1.0 - abs(ny - wave_y) * 5.0)
            hue = (nx * 0.8 + t * 0.45 + 0.15 * f_mid) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 0.94, 0.1 + 0.9 * (glow ** 1.4), bytes_per_led))

        elif preset == "music_pitch_spectrum":
            band = nx * 6.0 * scale
            b_idx = int(band)
            env = 0.2 + 0.78 * (0.5 + 0.5 * math.sin((t * (1.8 + (b_idx % 4) * 0.6) + b_idx * 0.9) * tau))
            if ny <= env:
                hue = (band / 6.0 + t * 0.18 + ny * 0.18) % 1.0
                buf.extend(_hsv_to_rgb_bytes(hue, 0.95, 0.45 + 0.55 * (ny / max(0.1, env)), bytes_per_led))
            else:
                trail = max(0.0, 1.0 - (ny - env) * 4.5) * 0.35
                buf.extend(_hsv_to_rgb_bytes((band / 6.0 + t * 0.18) % 1.0, 0.9, trail, bytes_per_led))

        elif preset == "music_bpm_strobe":
            slot = int(t * 4.0)
            sub = (t * 4.0) % 1.0
            flash = max(0.0, 1.0 - sub * 5.0) ** 2
            on_beat = (slot % 2 == 0) or (sub < 0.2 and slot % 4 == 3)
            if on_beat and flash > 0.05:
                c = primary_rgb if slot % 3 == 0 else (secondary_rgb if slot % 3 == 1 else (255, 255, 255))
                buf.extend(_rgb_bytes(c[0] * flash, c[1] * flash, c[2] * flash, bytes_per_led, 180 * flash if slot % 3 == 2 else 0))
            else:
                buf.extend(_rgb_bytes(tertiary_rgb[0] * 0.08, tertiary_rgb[1] * 0.08, tertiary_rgb[2] * 0.12, bytes_per_led))

        elif preset == "music_audio_halo":
            dx = nx - 0.5
            dy = ny - 0.5
            dist = math.hypot(dx, dy) * 2.0
            ang = (math.atan2(dy, dx) / tau) % 1.0
            sector = int(ang * 12.0)
            amp = 0.26 + 0.52 * (0.5 + 0.5 * math.sin((t * (2.0 + (sector % 3) * 0.7) + sector * 0.55) * tau))
            if abs(dist - amp) < 0.11:
                buf.extend(_hsv_to_rgb_bytes((ang + t * 0.3) % 1.0, 0.96, 1.0, bytes_per_led))
            elif dist < 0.24 * (0.7 + 0.3 * math.sin(t * 2.0 * tau)):
                buf.extend(_lerp_color(primary_rgb, (255, 255, 255), 0.4, bytes_per_led))
            else:
                fade = max(0.0, 1.0 - dist * 1.1) * 0.18
                buf.extend(_rgb_bytes(tertiary_rgb[0] * fade, tertiary_rgb[1] * fade, tertiary_rgb[2] * fade, bytes_per_led))

        elif preset == "music_waterfall_geq":
            band = min(11, max(0, int(nx * 12.0)))
            lvl_now = 0.15 + 0.8 * (0.5 + 0.5 * math.sin((t * (1.7 + (band % 5) * 0.45) + band * 0.65) * tau))
            lvl_hist = 0.15 + 0.8 * (0.5 + 0.5 * math.sin(((t - ny * 0.32) * (1.7 + (band % 5) * 0.45) + band * 0.65) * tau))
            if ny < 0.14:
                buf.extend(_hsv_to_rgb_bytes((band / 12.0 + t * 0.12) % 1.0, 0.95, lvl_now, bytes_per_led))
            elif abs(ny - lvl_now) < 0.055:
                buf.extend(_rgb_bytes(255, 255, 255, bytes_per_led, 200))
            else:
                glow = lvl_hist * max(0.08, 1.0 - ny * 0.72)
                buf.extend(_hsv_to_rgb_bytes((band / 12.0 + ny * 0.22 + t * 0.15) % 1.0, 0.92, glow, bytes_per_led))

        # -----------------------------------------------------------------
        # 8 New 2D Mapped Shaders (WLED 2D, Pixelblaze 2D, FastLED inspired)
        # -----------------------------------------------------------------
        elif preset == "mapped_lissajous":
            best = 0.0
            best_u = 0.0
            for k in range(14):
                tk = t * 1.15 - k * 0.032
                lx = 0.5 + 0.38 * math.sin((3.0 * tk * scale + 0.5) * tau * 0.35)
                ly = 0.5 + 0.38 * math.sin((2.0 * tk * scale) * tau * 0.35)
                d = math.hypot(nx - lx, ny - ly)
                w_k = max(0.0, 1.0 - d / 0.11) * (1.0 - k / 15.0)
                if w_k > best:
                    best = w_k
                    best_u = k / 14.0
            if best > 0.04:
                buf.extend(_lerp_color(primary_rgb, secondary_rgb, best_u, bytes_per_led))
            else:
                buf.extend(_rgb_bytes(tertiary_rgb[0] * 0.06, tertiary_rgb[1] * 0.06, tertiary_rgb[2] * 0.12, bytes_per_led))

        elif preset == "mapped_dna_spiral":
            ang = (ny * 2.4 * scale - t * 0.9) * tau
            sx1 = 0.5 + 0.32 * math.sin(ang)
            sx2 = 0.5 - 0.32 * math.sin(ang)
            g1 = max(0.0, 1.0 - abs(nx - sx1) * 7.5)
            g2 = max(0.0, 1.0 - abs(nx - sx2) * 7.5)
            rung_row = abs(((ny * 8.0 * scale - t * 2.5) % 1.0) - 0.5)
            lo_x, hi_x = min(sx1, sx2), max(sx1, sx2)
            rung = (1.0 - rung_row * 6.0) if (rung_row < 0.16 and lo_x <= nx <= hi_x) else 0.0
            r_ch = primary_rgb[0] * g1 + secondary_rgb[0] * g2 + tertiary_rgb[0] * rung * 0.85
            g_ch = primary_rgb[1] * g1 + secondary_rgb[1] * g2 + tertiary_rgb[1] * rung * 0.85
            b_ch = primary_rgb[2] * g1 + secondary_rgb[2] * g2 + tertiary_rgb[2] * rung * 0.85
            buf.extend(_rgb_bytes(r_ch, g_ch, b_ch, bytes_per_led))

        elif preset == "mapped_metaballs_2d":
            b1x = 0.5 + 0.28 * math.sin(t * 0.9 * tau)
            b1y = 0.5 + 0.28 * math.cos(t * 1.1 * tau)
            b2x = 0.5 + 0.3 * math.cos(t * 0.7 * tau + 1.0)
            b2y = 0.5 + 0.25 * math.sin(t * 1.3 * tau + 0.5)
            b3x = 0.5 + 0.22 * math.sin(t * 1.4 * tau + 2.4)
            b3y = 0.5 + 0.3 * math.cos(t * 0.8 * tau + 2.0)
            field = (
                0.022 / (math.hypot(nx - b1x, ny - b1y) ** 2 + 0.015)
                + 0.022 / (math.hypot(nx - b2x, ny - b2y) ** 2 + 0.015)
                + 0.018 / (math.hypot(nx - b3x, ny - b3y) ** 2 + 0.015)
            ) * max(0.5, scale * 0.8)
            norm_f = max(0.0, min(1.0, (field - 0.85) * 0.65))
            if norm_f > 0.15:
                hue = (norm_f * 0.45 + t * 0.22 + (nx - ny) * 0.12) % 1.0
                buf.extend(_hsv_to_rgb_bytes(hue, 0.92, min(1.0, norm_f * 1.25), bytes_per_led))
            else:
                buf.extend(_rgb_bytes(8, 6, 22, bytes_per_led))

        elif preset == "mapped_raindrops_2d":
            energy = 0.0
            for ri in range(3):
                lt = (t * (0.65 + ri * 0.12) + ri * 0.333) % 1.0
                cx = 0.2 + ((ri * 37 + int(t * 0.65 + ri * 0.333) * 53) % 60) / 100.0
                cy = 0.2 + ((ri * 29 + int(t * 0.65 + ri * 0.333) * 41) % 60) / 100.0
                d = math.hypot(nx - cx, ny - cy)
                ring_d = abs(d - lt * 0.55)
                if ring_d < 0.065:
                    energy += (1.0 - ring_d / 0.065) * (1.0 - lt)
            e = max(0.0, min(1.0, energy))
            buf.extend(_lerp_color((5, 14, 34), secondary_rgb if e < 0.6 else primary_rgb, e, bytes_per_led))

        elif preset == "mapped_sun_radiation":
            dx = nx - 0.5
            dy = ny - 0.5
            dist = math.hypot(dx, dy) * 2.0
            ang = math.atan2(dy, dx)
            rays = 0.5 + 0.5 * math.sin(ang * 10.0 * scale - t * 2.0 * tau + dist * 4.0)
            core = max(0.0, 1.0 - dist * 0.85)
            flare = max(0.0, min(1.0, core * 0.72 + rays * (1.0 - min(1.0, dist)) * 0.62))
            if flare > 0.72:
                buf.extend(_lerp_color((255, 190, 40), (255, 255, 220), (flare - 0.72) / 0.28, bytes_per_led))
            elif flare > 0.32:
                buf.extend(_lerp_color(primary_rgb, (255, 190, 40), (flare - 0.32) / 0.4, bytes_per_led))
            else:
                buf.extend(_lerp_color((20, 4, 2), primary_rgb, flare / 0.32, bytes_per_led))

        elif preset == "mapped_julia_fractal":
            zx = (nx - 0.5) * (2.6 / max(0.4, scale))
            zy = (ny - 0.5) * (2.6 / max(0.4, scale))
            cr = 0.7885 * math.cos(t * 0.45 * tau)
            ci = 0.7885 * math.sin(t * 0.45 * tau)
            iters = 0
            max_iter = 10
            while zx * zx + zy * zy < 4.0 and iters < max_iter:
                zx, zy = zx * zx - zy * zy + cr, 2.0 * zx * zy + ci
                iters += 1
            if iters == max_iter:
                buf.extend(_rgb_bytes(tertiary_rgb[0] * 0.2, tertiary_rgb[1] * 0.2, tertiary_rgb[2] * 0.35, bytes_per_led))
            else:
                frac = iters / float(max_iter)
                buf.extend(_hsv_to_rgb_bytes((frac * 0.85 + t * 0.22) % 1.0, 0.94, 0.25 + 0.75 * frac, bytes_per_led))

        elif preset == "mapped_bouncing_balls":
            br, bg, bb = 6.0, 6.0, 18.0
            for bi in range(4):
                bx = 0.16 + bi * 0.22 + 0.05 * math.sin((t * 0.7 + bi) * tau)
                bounce = abs(math.sin((t * (1.25 + bi * 0.22) + bi * 0.41) * math.pi))
                by = 0.1 + 0.78 * (bounce ** 0.72)
                d = math.hypot(nx - bx, ny - by)
                if d < 0.12:
                    k = (1.0 - d / 0.12) ** 1.3
                    c = primary_rgb if bi % 3 == 0 else (secondary_rgb if bi % 3 == 1 else tertiary_rgb)
                    br = max(br, c[0] * k + 35 * (k ** 3))
                    bg = max(bg, c[1] * k + 35 * (k ** 3))
                    bb = max(bb, c[2] * k + 35 * (k ** 3))
            buf.extend(_rgb_bytes(br, bg, bb, bytes_per_led))

        elif preset == "mapped_twinklefox":
            seed = ((idx * 2654435761) & 0xFFFFFFFF) / 0xFFFFFFFF
            spd = 0.7 + (idx % 7) * 0.18
            wave = 0.5 + 0.5 * math.sin((t * spd + seed * 6.0) * tau)
            tw = wave ** 2.6
            pal_pos = (seed + ny * 0.35 + t * 0.15) % 1.0
            if pal_pos < 0.33:
                c = _lerp_color(primary_rgb, secondary_rgb, pal_pos * 3.0, 3)
            elif pal_pos < 0.66:
                c = _lerp_color(secondary_rgb, tertiary_rgb, (pal_pos - 0.33) * 3.0, 3)
            else:
                c = _lerp_color(tertiary_rgb, (255, 244, 214), (pal_pos - 0.66) * 3.0, 3)
            buf.extend(_rgb_bytes(c[0] * tw + 6, c[1] * tw + 5, c[2] * tw + 12, bytes_per_led, 180 * tw if pal_pos > 0.75 else 0))

        # -----------------------------------------------------------------
        # 8 New True 3D Volumetric Shaders (depend genuinely on nz!)
        # -----------------------------------------------------------------
        elif preset == "vol3d_rotating_plane":
            dx, dy, dz = nx - 0.5, ny - 0.5, nz - 0.5
            ang_y = t * 0.85 * tau
            ang_x = math.sin(t * 0.45 * tau) * 0.9
            n_x = math.cos(ang_y) * math.cos(ang_x)
            n_y = math.sin(ang_x)
            n_z = math.sin(ang_y) * math.cos(ang_x)
            signed_d = dx * n_x + dy * n_y + dz * n_z
            if abs(signed_d) < 0.085 / max(0.5, scale * 0.7):
                buf.extend(_rgb_bytes(255, 250, 235, bytes_per_led, 220))
            elif signed_d > 0:
                fade = max(0.22, 1.0 - signed_d * 1.4)
                buf.extend(_rgb_bytes(primary_rgb[0] * fade, primary_rgb[1] * fade, primary_rgb[2] * fade, bytes_per_led))
            else:
                fade = max(0.22, 1.0 + signed_d * 1.4)
                buf.extend(_rgb_bytes(secondary_rgb[0] * fade, secondary_rgb[1] * fade, secondary_rgb[2] * fade, bytes_per_led))

        elif preset == "vol3d_expanding_spheres":
            d3 = math.sqrt((nx - 0.5) ** 2 + (ny - 0.5) ** 2 + (nz - 0.5) ** 2) * 2.0
            wave = 0.5 + 0.5 * math.sin((d3 * 3.0 * scale - t * 2.0) * tau)
            hue = (d3 * 0.45 + t * 0.25) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 0.94, 0.1 + 0.9 * (wave ** 2.2), bytes_per_led))

        elif preset == "vol3d_barber_pole":
            dx = nx - 0.5
            dz = nz - 0.5
            az = math.atan2(dz, dx) / tau
            stripe = (az * 2.0 + ny * 1.8 * scale - t * 1.1) % 1.0
            if stripe < 0.34:
                buf.extend(_rgb_bytes(*primary_rgb, bytes_per_led))
            elif stripe < 0.66:
                buf.extend(_rgb_bytes(250, 245, 240, bytes_per_led, 180))
            else:
                buf.extend(_rgb_bytes(*secondary_rgb, bytes_per_led))

        elif preset == "vol3d_beacon_lighthouse":
            dx = nx - 0.5
            dz = nz - 0.5
            az = math.atan2(dz, dx)
            beam_ang = t * 1.2 * tau
            diff1 = abs(math.atan2(math.sin(az - beam_ang), math.cos(az - beam_ang)))
            diff2 = abs(math.atan2(math.sin(az - (beam_ang + math.pi)), math.cos(az - (beam_ang + math.pi))))
            b1 = max(0.0, 1.0 - diff1 / 0.55) ** 2
            b2 = max(0.0, 1.0 - diff2 / 0.55) ** 2
            r_ch = primary_rgb[0] * b1 + secondary_rgb[0] * b2 + 8
            g_ch = primary_rgb[1] * b1 + secondary_rgb[1] * b2 + 8
            b_ch = primary_rgb[2] * b1 + secondary_rgb[2] * b2 + 20
            buf.extend(_rgb_bytes(r_ch, g_ch, b_ch, bytes_per_led))

        elif preset == "vol3d_gyro_rings":
            dx, dy, dz = nx - 0.5, ny - 0.5, nz - 0.5
            a1, a2, a3 = t * 0.9 * tau, t * 1.25 * tau, t * 0.65 * tau
            # Ring 1 (XY rotated around Y)
            y1 = dy * math.cos(a1) - dz * math.sin(a1)
            z1 = dy * math.sin(a1) + dz * math.cos(a1)
            g1 = max(0.0, 1.0 - math.hypot(math.hypot(dx, y1) - 0.36, z1) * 9.0)
            # Ring 2 (YZ rotated around X)
            x2 = dx * math.cos(a2) - dz * math.sin(a2)
            z2 = dx * math.sin(a2) + dz * math.cos(a2)
            g2 = max(0.0, 1.0 - math.hypot(math.hypot(dy, z2) - 0.32, x2) * 9.0)
            # Ring 3 (XZ tilted)
            x3 = dx * math.cos(a3) - dy * math.sin(a3)
            y3 = dx * math.sin(a3) + dy * math.cos(a3)
            g3 = max(0.0, 1.0 - math.hypot(math.hypot(x3, dz) - 0.28, y3) * 9.0)
            r_ch = primary_rgb[0] * g1 + secondary_rgb[0] * g2 + tertiary_rgb[0] * g3
            g_ch = primary_rgb[1] * g1 + secondary_rgb[1] * g2 + tertiary_rgb[1] * g3
            b_ch = primary_rgb[2] * g1 + secondary_rgb[2] * g2 + tertiary_rgb[2] * g3
            buf.extend(_rgb_bytes(r_ch + 6, g_ch + 6, b_ch + 16, bytes_per_led))

        elif preset == "vol3d_cube_wireframe":
            dx, dy, dz = nx - 0.5, ny - 0.5, nz - 0.5
            ay, ax = t * 0.55 * tau, t * 0.35 * tau
            rx = dx * math.cos(ay) - dz * math.sin(ay)
            rz0 = dx * math.sin(ay) + dz * math.cos(ay)
            ry = dy * math.cos(ax) - rz0 * math.sin(ax)
            rz = dy * math.sin(ax) + rz0 * math.cos(ax)
            edge = (
                (1 if abs(rx) < 0.055 else 0)
                + (1 if abs(ry) < 0.055 else 0)
                + (1 if abs(rz) < 0.055 else 0)
            )
            if edge >= 2:
                buf.extend(_rgb_bytes(255, 255, 255, bytes_per_led, 220))
            else:
                oct_idx = (1 if rx >= 0 else 0) + (2 if ry >= 0 else 0) + (4 if rz >= 0 else 0)
                buf.extend(_hsv_to_rgb_bytes((oct_idx / 8.0 + t * 0.2) % 1.0, 0.9, 0.72, bytes_per_led))

        elif preset == "vol3d_volumetric_fireworks":
            br, bg, bb = 6.0, 6.0, 18.0
            for bi in range(3):
                lt = (t * 0.75 + bi * 0.333) % 1.0
                cx = 0.25 + bi * 0.25
                cy = 0.35 + 0.3 * math.sin(bi * 2.1 + 0.5)
                cz = 0.25 + ((bi * 0.3) % 0.5)
                if lt < 0.2:
                    d_launch = math.sqrt((nx - cx) ** 2 + (ny - (lt / 0.2) * cy) ** 2 + (nz - cz) ** 2)
                    if d_launch < 0.09:
                        br = bg = bb = 255.0
                else:
                    prog = (lt - 0.2) / 0.8
                    rad = prog * 0.48
                    d3 = math.sqrt((nx - cx) ** 2 + (ny - (cy - prog * 0.14)) ** 2 + (nz - cz) ** 2)
                    shell = abs(d3 - rad)
                    if shell < 0.075:
                        fade = (1.0 - prog) * (1.0 - shell / 0.075)
                        hue = (bi * 0.31 + t * 0.25) % 1.0
                        r_f, g_f, b_f = colorsys.hsv_to_rgb(hue, 0.95, fade)
                        br = max(br, r_f * 255.0)
                        bg = max(bg, g_f * 255.0)
                        bb = max(bb, b_f * 255.0)
            buf.extend(_rgb_bytes(br, bg, bb, bytes_per_led))

        elif preset == "vol3d_starfield_warp":
            dx = nx - 0.5
            dy = ny - 0.5
            r2 = math.hypot(dx, dy)
            ang = math.atan2(dy, dx) / tau
            sector = int((ang % 1.0) * 16.0)
            z_flow = (nz + t * (1.4 + (sector % 4) * 0.3)) % 1.0
            streak = math.sin((r2 * 4.0 * scale - t * 2.6 + sector * 0.7) * tau)
            if streak > 0.78 and z_flow > 0.35:
                k = ((streak - 0.78) / 0.22) * z_flow
                c = secondary_rgb if sector % 2 == 0 else primary_rgb
                buf.extend(_rgb_bytes(c[0] * k + 80 * (k ** 2), c[1] * k + 80 * (k ** 2), c[2] * k + 110 * (k ** 2), bytes_per_led, 200 * k))
            else:
                glow = z_flow * 0.08
                buf.extend(_rgb_bytes(tertiary_rgb[0] * glow + 4, tertiary_rgb[1] * glow + 6, tertiary_rgb[2] * glow + 18, bytes_per_led))

        else:
            hue = (ny + t) % 1.0
            buf.extend(_hsv_to_rgb_bytes(hue, 1.0, 1.0, bytes_per_led))

    if color_profile.upper() == "AWW" and bytes_per_led == 3:
        return _rgb_buffer_to_aww(buf)
    return bytes(buf)


def compile_procedural_movie(
    preset: str,
    coordinates: list[LedCoordinate],
    duration_seconds: float = 6.0,
    fps: int = 20,
    bytes_per_led: int = 3,
    params: dict[str, Any] | None = None,
    color_profile: str = "RGB",
    fit_mode: str | None = None,
) -> tuple[bytes, int, str]:
    """Compile a full multi-frame binary .movie buffer for Twinkly flash memory.

    Returns `(raw_buffer, frames_count, deterministic_unique_id)`.
    """
    clean_params = validate_effect_params(params)
    effective_fit = normalize_fit_mode(
        fit_mode if fit_mode is not None else clean_params.get("fit_mode"), "stretch"
    )
    clean_params["fit_mode"] = effective_fit

    _, clean_fps, frames_count = validate_movie_timing(duration_seconds, fps)
    mapped = map_coordinates(coordinates, fit_mode=effective_fit)
    if not mapped:
        mapped = [(0.5, i / 99.0, 0.5, True) for i in range(100)]

    full_buffer = bytearray()
    for frame_idx in range(frames_count):
        phase = frame_idx / float(frames_count)
        frame_bytes = generate_effect_frame(
            preset=preset,
            normalized_coords=mapped,
            phase=phase,
            bytes_per_led=bytes_per_led,
            params=clean_params,
            color_profile=color_profile,
        )
        full_buffer.extend(frame_bytes)

    raw_bytes = bytes(full_buffer)
    hasher = hashlib.sha256()
    hasher.update(raw_bytes)
    meta_blob = json.dumps(
        {
            "v": 4,
            "preset": preset,
            "fit_mode": effective_fit,
            "fps": clean_fps,
            "frames": frames_count,
            "leds": len(mapped),
            "bpl": bytes_per_led,
            "profile": color_profile.upper(),
            "params": clean_params,
        },
        sort_keys=True,
    ).encode("utf-8")
    hasher.update(meta_blob)
    digest = hasher.hexdigest()
    uid = f"{digest[0:8]}-{digest[8:12]}-4{digest[13:16]}-a{digest[17:20]}-{digest[20:32]}"
    return raw_bytes, frames_count, uid


def compile_2d_grid_movie(
    frames_grid: list[list[list[tuple[int, int, int] | list[int]]]],
    coordinates: list[LedCoordinate],
    fps: int = 20,
    bytes_per_led: int = 3,
    fit_mode: str = "stretch",
    color_profile: str = "RGB",
) -> tuple[bytes, int, str]:
    """Project a sequence of 2D RGB grids `[frame][row][col]` onto LED coordinates using 3 fit modes."""
    if not frames_grid:
        raise ValueError("frames_grid cannot be empty")
    if len(frames_grid) > MAX_FRAMES:
        raise ValueError(f"Too many frames ({len(frames_grid)} > {MAX_FRAMES})")
    if bytes_per_led not in (3, 4):
        raise ValueError(f"Unsupported bytes_per_led={bytes_per_led}; expected 3 or 4")

    max_grid_dim = 64
    max_total_grid_pixels = 120 * 64 * 64
    total_grid_pixels = 0
    for f_idx, grid in enumerate(frames_grid):
        gh = len(grid)
        if gh > max_grid_dim:
            raise ValueError(f"Grid height {gh} at frame {f_idx} exceeds limit {max_grid_dim}")
        gw = len(grid[0]) if gh > 0 else 0
        if gw > max_grid_dim:
            raise ValueError(f"Grid width {gw} at frame {f_idx} exceeds limit {max_grid_dim}")
        total_grid_pixels += gh * gw
        if total_grid_pixels > max_total_grid_pixels:
            raise ValueError(
                f"Total grid pixels ({total_grid_pixels}) exceed safety limit ({max_total_grid_pixels})"
            )

    effective_fit = normalize_fit_mode(fit_mode, "stretch")
    mapped = map_coordinates(coordinates, fit_mode=effective_fit)
    if not mapped:
        mapped = [(0.5, i / 99.0, 0.5, True) for i in range(100)]

    clean_fps = max(MIN_FPS, min(MAX_FPS, int(fps)))
    full_buf = bytearray()
    black = bytes(bytes_per_led)

    for grid in frames_grid:
        height = len(grid)
        width = len(grid[0]) if height > 0 else 0
        frame_buf = bytearray()
        for nx, ny, _nz, in_bounds in mapped:
            if not in_bounds or height == 0 or width == 0:
                frame_buf.extend(black)
                continue
            gx = max(0, min(width - 1, int(round(nx * (width - 1)))))
            gy = max(0, min(height - 1, int(round((1.0 - ny) * (height - 1)))))
            px = grid[gy][gx]
            r = px[0] if len(px) > 0 else 0
            g = px[1] if len(px) > 1 else 0
            b = px[2] if len(px) > 2 else 0
            w = px[3] if len(px) > 3 else 0
            frame_buf.extend(_rgb_bytes(r, g, b, bytes_per_led, w))

        if color_profile.upper() == "AWW" and bytes_per_led == 3:
            full_buf.extend(_rgb_buffer_to_aww(frame_buf))
        else:
            full_buf.extend(frame_buf)

    raw_bytes = bytes(full_buf)
    hasher = hashlib.sha256()
    hasher.update(raw_bytes)
    hasher.update(f"grid:{clean_fps}:{effective_fit}:{len(mapped)}".encode("ascii"))
    digest = hasher.hexdigest()
    uid = f"{digest[0:8]}-{digest[8:12]}-4{digest[13:16]}-a{digest[17:20]}-{digest[20:32]}"
    return raw_bytes, len(frames_grid), uid


def compile_custom_frames_movie(
    frames_rgb: list[list[list[int]]],
    bytes_per_led: int = 3,
    expected_led_count: int | None = None,
) -> tuple[bytes, int]:
    """Compile a user-created frame array from the Web Panel into a binary .movie buffer."""
    if not frames_rgb:
        raise ValueError("frames_rgb cannot be empty")
    if len(frames_rgb) > MAX_FRAMES:
        raise ValueError(f"Too many frames ({len(frames_rgb)} > {MAX_FRAMES})")
    if bytes_per_led not in (3, 4):
        raise ValueError(f"Unsupported bytes_per_led={bytes_per_led}; expected 3 or 4")

    first_len = len(frames_rgb[0])
    if first_len <= 0:
        raise ValueError("Each frame must contain at least 1 LED pixel")
    if expected_led_count is not None and first_len != expected_led_count:
        raise ValueError(
            f"Frame LED count ({first_len}) does not match device LED count ({expected_led_count})"
        )

    total_estimated = len(frames_rgb) * first_len * bytes_per_led
    if total_estimated > MAX_CUSTOM_FRAMES_BYTES:
        raise ValueError(
            f"Compiled movie exceeds memory budget ({total_estimated} bytes > {MAX_CUSTOM_FRAMES_BYTES})"
        )

    buf = bytearray()
    for idx, frame in enumerate(frames_rgb):
        if len(frame) != first_len:
            raise ValueError(
                f"Inconsistent LED count at frame {idx}: got {len(frame)}, expected {first_len}"
            )
        for pixel in frame:
            r = max(0, min(255, int(pixel[0]))) if len(pixel) > 0 else 0
            g = max(0, min(255, int(pixel[1]))) if len(pixel) > 1 else 0
            b = max(0, min(255, int(pixel[2]))) if len(pixel) > 2 else 0
            if bytes_per_led == 4:
                w = max(0, min(255, int(pixel[3]))) if len(pixel) > 3 else 0
                buf.extend((w, r, g, b))
            else:
                buf.extend((r, g, b))
    return bytes(buf), len(frames_rgb)
