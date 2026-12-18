"""Twinkly Cloud account sync, effect packs, and rich curated effect gallery catalog."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Any

import aiohttp

from .discovery import (
    DiscoveredTwinklyDevice,
    async_discover_twinkly_devices,
    async_probe_discovered_host,
)

_LOGGER = logging.getLogger(__name__)

TWINKLY_CLOUD_BASE = "https://api.twinkly.com/v2"

# Mobile-app filter tags matching the Twinkly Gallery screenshots
ALL_GALLERY_TAGS: list[dict[str, str]] = [
    {"id": "Ambience", "label": "Ambience", "icon": "🌿"},
    {"id": "Pixelart", "label": "Pixelart", "icon": "▦"},
    {"id": "24X24", "label": "24X24", "icon": "⊞"},
    {"id": "Art", "label": "Art", "icon": "✦"},
    {"id": "32X32", "label": "32X32", "icon": "⊞"},
    {"id": "16X16", "label": "16X16", "icon": "⊞"},
    {"id": "8X8", "label": "8X8", "icon": "⊞"},
    {"id": "3D", "label": "3D", "icon": "★"},
    {"id": "Christmas", "label": "Christmas", "icon": "🎄"},
    {"id": "Celebration", "label": "Celebration", "icon": "🎉"},
    {"id": "Advent", "label": "Advent", "icon": "🕯"},
    {"id": "Gaming", "label": "Gaming", "icon": "🎮"},
    {"id": "2024", "label": "2024", "icon": "📅"},
    {"id": "2025", "label": "2025", "icon": "★"},
    {"id": "10Years", "label": "10Years", "icon": "✨"},
    {"id": "Halloween", "label": "Halloween", "icon": "🎃"},
    {"id": "Music", "label": "Music", "icon": "🎵"},
]


def _tpl(
    tid: str,
    name: str,
    category: str,
    preset: str,
    tags: list[str],
    created_at: str,
    description: str,
    c1: str,
    c2: str,
    c3: str,
    *,
    fps: int = 22,
    duration: float = 6.0,
    speed: float = 1.0,
    scale: float = 1.0,
    pack_id: str | None = None,
    compatibility: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": tid,
        "name": name,
        "category": category,
        "preset": preset,
        "tags": tags,
        "pack_id": pack_id,
        "created_at": created_at,
        "compatibility": compatibility or ["all"],
        "source": "builtin",
        "preview_url": "",
        "fps": fps,
        "duration": duration,
        "params": {
            "speed": speed,
            "scale": scale,
            "primary_color": c1,
            "secondary_color": c2,
            "tertiary_color": c3,
        },
        "description": description,
    }


# 38 rich gallery templates covering every tag & pack in the Twinkly mobile app
CURATED_GALLERY_TEMPLATES: list[dict[str, Any]] = [
    # --- Classics & App Gallery Favorites ---
    _tpl(
        "gallery_snow",
        "Snow",
        "Christmas",
        "snow",
        ["Christmas", "Ambience", "3D"],
        "2023-11-01",
        "Мягкий зимний снегопад с мерцающими снежинками",
        "#e0f2fe", "#93c5fd", "#1e3a8a",
        fps=24, duration=6.0, speed=0.9, pack_id="pack_frozen",
    ),
    _tpl(
        "gallery_rainbow_spiral",
        "Rainbow",
        "Classic",
        "rainbow_wave",
        ["Art", "3D", "Celebration"],
        "2022-01-15",
        "Плавная 3D радужная волна по реальным координатам диодов",
        "#ff0055", "#00ffcc", "#ffcc00",
        fps=24, duration=6.0, speed=1.0, scale=1.2,
    ),
    _tpl(
        "gallery_snake",
        "Snake",
        "Gaming",
        "snake",
        ["Pixelart", "Gaming", "8X8", "16X16"],
        "2023-05-12",
        "Динамичные бегущие полосы в стиле ретро-змейки",
        "#2563eb", "#fef3c7", "#00f0ff",
        fps=25, duration=6.0, speed=1.1, scale=1.1, pack_id="pack_gaming",
    ),
    _tpl(
        "gallery_bright_twinkle",
        "Bright Twinkle",
        "Ambience",
        "bright_twinkle",
        ["Ambience", "Christmas", "Celebration"],
        "2022-11-20",
        "Яркое праздничное мерцание белыми и неоновыми искрами",
        "#d946ef", "#fef08a", "#ffffff",
        fps=24, duration=6.0, speed=1.0, pack_id="pack_christmas",
    ),
    _tpl(
        "gallery_candy_cane",
        "Candy Cane",
        "Christmas",
        "candy_cane",
        ["Christmas", "Art", "16X16"],
        "2022-12-01",
        "Классические красно-белые диагональные карамельные полосы",
        "#ef4444", "#ffffff", "#dc2626",
        fps=22, duration=6.0, speed=0.9, scale=1.0, pack_id="pack_christmas",
    ),
    _tpl(
        "gallery_diagonal_stripes",
        "Diagonal Stripes",
        "Art",
        "diagonal_stripes",
        ["Art", "Celebration", "24X24"],
        "2023-03-10",
        "Трёхцветные контрастные диагональные полосы",
        "#ec4899", "#06b6d4", "#facc15",
        fps=24, duration=6.0, speed=1.0, scale=1.0,
    ),
    # --- Frozen Pack ---
    _tpl(
        "gallery_frozen_ice",
        "Frozen Crystals",
        "Frozen",
        "frozen_ice",
        ["Christmas", "Ambience", "3D", "2025"],
        "2025-01-05",
        "Ледяные кристаллы с глубоким сапфировым и ледяным сиянием",
        "#38bdf8", "#e0f2fe", "#1e3a8a",
        fps=22, duration=7.0, speed=0.85, pack_id="pack_frozen",
    ),
    _tpl(
        "gallery_glacier_waves",
        "Glacier Waves",
        "Frozen",
        "glacier_waves",
        ["Ambience", "Art", "3D"],
        "2024-12-10",
        "Плавные волны северных ледников",
        "#0284c7", "#bae6fd", "#0f172a",
        fps=20, duration=7.0, speed=0.75, pack_id="pack_frozen",
    ),
    _tpl(
        "gallery_diamond_snow",
        "Diamond Starlight",
        "Frozen",
        "sparkle_twinkle",
        ["Christmas", "Ambience", "2024"],
        "2024-01-08",
        "Глубокое сапфировое небо с яркими алмазными искрами",
        "#1e3a8a", "#ffffff", "#93c5fd",
        fps=24, duration=6.0, speed=1.0, pack_id="pack_frozen",
    ),
    # --- Christmas & Advent Pack ---
    _tpl(
        "gallery_christmas_tree",
        "Classic Tree Glow",
        "Christmas",
        "christmas_tree",
        ["Christmas", "3D", "2024"],
        "2024-11-28",
        "Зелёная хвоя с разноцветными игрушками и золотой звездой",
        "#15803d", "#facc15", "#dc2626",
        fps=20, duration=6.0, speed=0.9, pack_id="pack_christmas",
        compatibility=["string", "curtain", "all"],
    ),
    _tpl(
        "gallery_advent_candles",
        "Advent Candles",
        "Advent",
        "advent_candles",
        ["Advent", "Christmas", "Ambience"],
        "2024-12-01",
        "Четыре тёплые мерцающие свечи Адвента",
        "#fbbf24", "#f97316", "#7c2d12",
        fps=22, duration=6.0, speed=1.0, pack_id="pack_christmas",
        compatibility=["curtain", "matrix", "all"],
    ),
    _tpl(
        "gallery_cozy_hearth",
        "Cozy Fireplace",
        "Christmas",
        "fire_flame",
        ["Ambience", "Christmas", "Advent"],
        "2022-11-10",
        "Живое тёплое пламя камина снизу вверх",
        "#ff4500", "#ffa500", "#ffd700",
        fps=25, duration=6.0, speed=1.1, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_gold_champagne",
        "Gold & Champagne",
        "10Years",
        "sparkle_twinkle",
        ["10Years", "Celebration", "Ambience", "2025"],
        "2025-01-01",
        "Тёплое золотое свечение с деликатными брызгами шампанского",
        "#b45309", "#fef08a", "#f59e0b",
        fps=20, duration=6.0, speed=0.75, pack_id="pack_10years",
    ),
    # --- Celebration & New Year ---
    _tpl(
        "gallery_fireworks",
        "New Year Fireworks",
        "Celebration",
        "fireworks",
        ["Celebration", "2025", "3D"],
        "2025-01-02",
        "Яркие залпы праздничного салюта с рассыпающимися искрами",
        "#f43f5e", "#facc15", "#38bdf8",
        fps=26, duration=6.0, speed=1.1, pack_id="pack_celebration",
    ),
    _tpl(
        "gallery_confetti_party",
        "Confetti Party",
        "Celebration",
        "confetti_party",
        ["Celebration", "2024", "2025"],
        "2024-12-28",
        "Разноцветное праздничное конфетти в движении",
        "#ec4899", "#22d3ee", "#facc15",
        fps=24, duration=6.0, speed=1.0, pack_id="pack_celebration",
    ),
    _tpl(
        "gallery_anniversary_gold",
        "10Years Anniversary",
        "10Years",
        "anniversary_gold",
        ["10Years", "Celebration", "Art", "2025"],
        "2025-02-01",
        "Юбилейная золотая коллекция с благородными переливами",
        "#f59e0b", "#fef08a", "#92400e",
        fps=24, duration=6.0, speed=0.95, pack_id="pack_10years",
    ),
    _tpl(
        "gallery_helix_3d",
        "3D Double Helix",
        "3D",
        "helix_3d",
        ["3D", "Art", "2025"],
        "2025-02-14",
        "Объёмная двойная спираль, идеально подходящая для 3D-деревьев",
        "#f43f5e", "#06b6d4", "#8b5cf6",
        fps=25, duration=6.0, speed=1.0, scale=1.0, pack_id="pack_celebration",
    ),
    _tpl(
        "gallery_vortex_3d",
        "3D Color Vortex",
        "3D",
        "vortex_3d",
        ["3D", "Art", "Celebration"],
        "2024-08-19",
        "Вращающийся радужный вихрь из центра композиции",
        "#a855f7", "#06b6d4", "#facc15",
        fps=25, duration=6.0, speed=1.1, scale=1.0, pack_id="pack_celebration",
    ),
    # --- Ambience & Nature ---
    _tpl(
        "gallery_nordic_aurora",
        "Nordic Aurora",
        "Ambience",
        "aurora_borealis",
        ["Ambience", "Art", "3D"],
        "2023-09-20",
        "Северное сияние с изумрудными и фиолетовыми переливами",
        "#00ff88", "#00b8ff", "#7b2cbf",
        fps=20, duration=8.0, speed=0.8, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_sunset_horizon",
        "Malibu Sunset",
        "Ambience",
        "gradient_flow",
        ["Ambience", "Art"],
        "2023-07-04",
        "Мягкий перетекающий закатный градиент из трёх цветов",
        "#ff1e56", "#ffac41", "#6a0572",
        fps=20, duration=7.0, speed=0.85, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_ocean_caustics",
        "Ocean Caustics",
        "Ambience",
        "ocean_caustics",
        ["Ambience", "Art", "2024"],
        "2024-06-15",
        "Блики солнечного света на глубокой океанской воде",
        "#0284c7", "#67e8f9", "#0c4a6e",
        fps=22, duration=7.0, speed=0.9, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_lava_lamp",
        "Lava Lamp",
        "Ambience",
        "lava_lamp",
        ["Ambience", "Art"],
        "2023-10-05",
        "Плавные светящиеся капли в стиле ретро лава-лампы",
        "#f97316", "#ec4899", "#4c1d95",
        fps=20, duration=8.0, speed=0.7, pack_id="pack_ambience",
    ),
    # --- Gaming & Cyber ---
    _tpl(
        "gallery_cyberpunk_plasma",
        "Cyberpunk Plasma",
        "Gaming",
        "plasma_2d",
        ["Gaming", "Art", "24X24", "32X32"],
        "2024-03-14",
        "Неоновая интерференционная 2D/3D плазма в стиле киберпанк",
        "#ff007f", "#00f0ff", "#7000ff",
        fps=25, duration=6.0, speed=1.2, scale=1.3, pack_id="pack_gaming",
    ),
    _tpl(
        "gallery_matrix_code",
        "Digital Matrix Rain",
        "Gaming",
        "matrix_rain",
        ["Gaming", "Pixelart", "16X16", "32X32"],
        "2023-08-22",
        "Падающие вертикальные капли цифрового дождя",
        "#00ff41", "#008f11", "#ccffdd",
        fps=25, duration=6.0, speed=1.1, pack_id="pack_gaming",
    ),
    _tpl(
        "gallery_neon_grid",
        "Synthwave Neon Grid",
        "Gaming",
        "neon_grid",
        ["Gaming", "Art", "16X16", "24X24"],
        "2024-05-01",
        "Неоновая ретровейв-сетка с градиентом заката",
        "#f43f5e", "#06b6d4", "#1e1b4b",
        fps=24, duration=6.0, speed=1.0, pack_id="pack_gaming",
    ),
    # --- Pixel Art ---
    _tpl(
        "gallery_pixel_heart",
        "Pixel Heart Beat",
        "Pixelart",
        "pixel_heart",
        ["Pixelart", "8X8", "16X16", "Celebration"],
        "2024-02-14",
        "Пульсирующее пиксельное сердце",
        "#f43f5e", "#fbcfe8", "#4c0519",
        fps=20, duration=4.0, speed=1.0, pack_id="pack_pixelart",
        compatibility=["matrix", "curtain", "all"],
    ),
    _tpl(
        "gallery_pixel_arcade",
        "Arcade Invader",
        "Pixelart",
        "pixel_arcade",
        ["Pixelart", "Gaming", "8X8", "16X16", "24X24", "32X32"],
        "2024-04-02",
        "Классический аркадный спрайт с радужной переливкой",
        "#22d3ee", "#facc15", "#7c3aed",
        fps=20, duration=5.0, speed=1.0, pack_id="pack_pixelart",
        compatibility=["matrix", "curtain", "all"],
    ),
    # --- Halloween ---
    _tpl(
        "gallery_halloween_pumpkin",
        "Glowing Pumpkin",
        "Halloween",
        "halloween_pumpkin",
        ["Halloween", "Pixelart", "8X8", "16X16"],
        "2024-10-20",
        "Тыква Джека с мерцающим пламенем внутри",
        "#f97316", "#facc15", "#2e1065",
        fps=22, duration=5.0, speed=1.0, pack_id="pack_halloween",
        compatibility=["matrix", "curtain", "all"],
    ),
    _tpl(
        "gallery_ghost_wisp",
        "Ghost Wisp",
        "Halloween",
        "ghost_wisp",
        ["Halloween", "Ambience"],
        "2024-10-25",
        "Плавающие изумрудные огоньки на тёмно-фиолетовом фоне",
        "#a7f3d0", "#34d399", "#1e1b4b",
        fps=22, duration=6.0, speed=0.9, pack_id="pack_halloween",
    ),
    # --- Music & 3rd-Party Converted Audio-Reactive Presets (8) ---
    _tpl(
        "gallery_party_equalizer",
        "Club Equalizer Spectrum",
        "Music",
        "equalizer_bars",
        ["Music", "Celebration", "Gaming"],
        "2023-06-01",
        "Вертикальные столбики частотного анализатора с пиковыми точками",
        "#00f5d4", "#f15bb5", "#fee440",
        fps=30, duration=5.0, speed=1.4, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_bpm_pulse",
        "BPM Hue Pulse (LedFx)",
        "Music",
        "music_bpm_pulse",
        ["Music", "Celebration", "2025"],
        "2025-01-10",
        "Сторонний пресет (LedFx): импульсная смена оттенков в такт BPM",
        "#ec4899", "#06b6d4", "#facc15",
        fps=30, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_vu_center",
        "Center VU Meter (xled_plus)",
        "Music",
        "music_vu_center",
        ["Music", "Gaming", "16X16"],
        "2025-01-12",
        "Сторонний пресет (xled_plus): симметричный стерео VU-метр из центра",
        "#22c55e", "#facc15", "#ef4444",
        fps=30, duration=5.0, speed=1.3, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_freq_waves",
        "Frequency Waves (LedFx)",
        "Music",
        "music_frequency_waves",
        ["Music", "Ambience", "Art"],
        "2025-01-14",
        "Сторонний пресет: двойные осциллографические волны частот",
        "#ff007f", "#00f0ff", "#7000ff",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_bass_ripples",
        "Bass Ripples (LedFx)",
        "Music",
        "music_bass_ripples",
        ["Music", "3D", "Celebration"],
        "2025-01-16",
        "Сторонний пресет: расходящиеся из центра басовые кольца",
        "#a855f7", "#22d3ee", "#f43f5e",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_psychedelica",
        "Psychedelica",
        "Music",
        "music_psychedelica",
        ["Music", "Art", "Celebration"],
        "2025-01-18",
        "Психоделические частотные вспышки и цветовые интерференции",
        "#ff00aa", "#00ffaa", "#ffaa00",
        fps=30, duration=5.0, speed=1.3, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_red_vertigo",
        "Red Vertigo",
        "Music",
        "music_red_vertigo",
        ["Music", "Art", "Gaming"],
        "2025-01-20",
        "Энергичные красно-белые вращающиеся спирали в ритм музыки",
        "#ef4444", "#ffffff", "#991b1b",
        fps=30, duration=5.0, speed=1.3, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_dancing_bands",
        "Dancing Bands",
        "Music",
        "music_dancing_bands",
        ["Music", "Celebration", "3D"],
        "2025-01-22",
        "Танцующие горизонтальные цветовые ленты",
        "#06b6d4", "#ec4899", "#facc15",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
]

# 9 Curated Effect Packs matching the mobile app "Наборы эффектов" screen
CURATED_EFFECT_PACKS: list[dict[str, Any]] = [
    {
        "id": "pack_frozen",
        "name": "Frozen",
        "category": "Christmas",
        "description": "Ледяная зимняя коллекция со снегом и синими кристаллами",
        "accent_gradient": "linear-gradient(135deg, #0f172a 0%, #1d4ed8 55%, #38bdf8 100%)",
        "effect_ids": [
            "gallery_frozen_ice",
            "gallery_glacier_waves",
            "gallery_snow",
            "gallery_diamond_snow",
        ],
    },
    {
        "id": "pack_christmas",
        "name": "Christmas Classics",
        "category": "Christmas",
        "description": "Традиционные рождественские огни, свечи Адвента и карамель",
        "accent_gradient": "linear-gradient(135deg, #450a0a 0%, #dc2626 55%, #166534 100%)",
        "effect_ids": [
            "gallery_christmas_tree",
            "gallery_candy_cane",
            "gallery_advent_candles",
            "gallery_bright_twinkle",
        ],
    },
    {
        "id": "pack_celebration",
        "name": "Celebration & NY",
        "category": "Celebration",
        "description": "Салют, конфетти и объёмные 3D-спирали для вечеринок",
        "accent_gradient": "linear-gradient(135deg, #3b0764 0%, #ec4899 55%, #f59e0b 100%)",
        "effect_ids": [
            "gallery_fireworks",
            "gallery_confetti_party",
            "gallery_helix_3d",
            "gallery_vortex_3d",
        ],
    },
    {
        "id": "pack_music",
        "name": "Club & Music",
        "category": "Music",
        "description": "Сторонние светомузыкальные пресеты (LedFx, xled_plus, BPM, VU)",
        "accent_gradient": "linear-gradient(135deg, #042f2e 0%, #06b6d4 50%, #ec4899 100%)",
        "effect_ids": [
            "gallery_party_equalizer",
            "gallery_music_bpm_pulse",
            "gallery_music_vu_center",
            "gallery_music_bass_ripples",
            "gallery_music_freq_waves",
            "gallery_music_psychedelica",
            "gallery_music_red_vertigo",
            "gallery_music_dancing_bands",
        ],
    },
    {
        "id": "pack_ambience",
        "name": "Ambience & Zen",
        "category": "Ambience",
        "description": "Северное сияние, океанские блики, закат и тёплый камин",
        "accent_gradient": "linear-gradient(135deg, #064e3b 0%, #0284c7 55%, #7e22ce 100%)",
        "effect_ids": [
            "gallery_nordic_aurora",
            "gallery_ocean_caustics",
            "gallery_sunset_horizon",
            "gallery_lava_lamp",
            "gallery_cozy_hearth",
        ],
    },
    {
        "id": "pack_gaming",
        "name": "Cyber Gaming",
        "category": "Gaming",
        "description": "Неоновая сетка, плазма, матричный дождь и ретро-змейка",
        "accent_gradient": "linear-gradient(135deg, #09090b 0%, #7c3aed 55%, #00f0ff 100%)",
        "effect_ids": [
            "gallery_cyberpunk_plasma",
            "gallery_matrix_code",
            "gallery_neon_grid",
            "gallery_snake",
        ],
    },
    {
        "id": "pack_pixelart",
        "name": "Pixel Art Studio",
        "category": "Pixelart",
        "description": "Пиксельные спрайты для матриц Squares и занавесок Curtain",
        "accent_gradient": "linear-gradient(135deg, #1e1b4b 0%, #e11d48 55%, #facc15 100%)",
        "effect_ids": [
            "gallery_pixel_heart",
            "gallery_pixel_arcade",
            "gallery_snake",
            "gallery_halloween_pumpkin",
        ],
    },
    {
        "id": "pack_halloween",
        "name": "Halloween Night",
        "category": "Halloween",
        "description": "Мистические тыквы и блуждающие призрачные огоньки",
        "accent_gradient": "linear-gradient(135deg, #2e1065 0%, #ea580c 60%, #facc15 100%)",
        "effect_ids": [
            "gallery_halloween_pumpkin",
            "gallery_ghost_wisp",
            "gallery_lava_lamp",
        ],
    },
    {
        "id": "pack_10years",
        "name": "10Years Gold",
        "category": "10Years",
        "description": "Золотая юбилейная серия с эффектом шампанского",
        "accent_gradient": "linear-gradient(135deg, #451a03 0%, #d97706 55%, #fef08a 100%)",
        "effect_ids": [
            "gallery_anniversary_gold",
            "gallery_gold_champagne",
            "gallery_bright_twinkle",
        ],
    },
]


def _guess_preset_for_cloud_effect(name: str, tags: list[str]) -> str:
    """Map an arbitrary cloud effect record to the closest local procedural shader preset."""
    blob = f"{name} {' '.join(tags)}".lower()
    mapping: tuple[tuple[tuple[str, ...], str], ...] = (
        (("snow", "winter", "blizzard"), "snow"),
        (("ice", "frozen", "frost", "crystal"), "frozen_ice"),
        (("glacier", "arctic"), "glacier_waves"),
        (("aurora", "northern"), "aurora_borealis"),
        (("firework", "salute", "sparkler"), "fireworks"),
        (("fire", "flame", "hearth", "candle"), "fire_flame"),
        (("advent",), "advent_candles"),
        (("candy", "cane", "peppermint"), "candy_cane"),
        (("snake", "worm"), "snake"),
        (("matrix", "rain", "digital"), "matrix_rain"),
        (("pumpkin", "halloween", "jack"), "halloween_pumpkin"),
        (("ghost", "spook", "boo"), "ghost_wisp"),
        (("heart", "love", "valentine"), "pixel_heart"),
        (("arcade", "pixel", "invader", "mario", "pacman"), "pixel_arcade"),
        (("confetti", "party"), "confetti_party"),
        (("ocean", "water", "sea", "wave"), "ocean_caustics"),
        (("lava", "lamp", "blob"), "lava_lamp"),
        (("grid", "synth", "cyber", "neon"), "neon_grid"),
        (("plasma",), "plasma_2d"),
        (("helix", "spiral", "dna"), "helix_3d"),
        (("vortex", "swirl", "tunnel"), "vortex_3d"),
        (("gold", "champagne", "10years"), "anniversary_gold"),
        (("tree", "xmas", "christmas"), "christmas_tree"),
        (("stripe", "diagonal", "barber"), "diagonal_stripes"),
        (("bpm", "beat"), "music_bpm_pulse"),
        (("vu", "meter"), "music_vu_center"),
        (("equalizer", "eq", "spectrum"), "equalizer_bars"),
        (("bass", "ripple"), "music_bass_ripples"),
        (("psychedel",), "music_psychedelica"),
        (("vertigo",), "music_red_vertigo"),
        (("twinkle", "star", "sparkle"), "bright_twinkle"),
        (("sunset", "gradient"), "gradient_flow"),
        (("rainbow",), "rainbow_wave"),
    )
    for keywords, preset in mapping:
        if any(kw in blob for kw in keywords):
            return preset
    return "rainbow_wave"


@dataclass(slots=True)
class CloudAccountResult:
    """Result of cloud login and hybrid LAN + Cloud device/scene discovery."""

    authenticated: bool = False
    email: str = ""
    devices: list[DiscoveredTwinklyDevice] = field(default_factory=list)
    cloud_devices: list[DiscoveredTwinklyDevice] = field(default_factory=list)
    lan_only_devices: list[DiscoveredTwinklyDevice] = field(default_factory=list)
    scenes: list[str] = field(default_factory=list)
    compositions: dict[str, str] = field(default_factory=dict)  # group_uid -> name
    cloud_error: str = ""


def _normalize_mac(raw_mac: str) -> str:
    """Normalize MAC address to lowercase colon-separated aa:bb:cc:dd:ee:ff."""
    clean = (raw_mac or "").replace(":", "").replace("-", "").strip().lower()
    if len(clean) == 12:
        return ":".join(clean[i : i + 2] for i in range(0, 12, 2))
    return clean


def _extract_token(data: Any) -> str | None:
    """Extract bearer token from Twinkly Cloud /v2/auth response."""
    if not isinstance(data, dict):
        return None
    for key in (
        "access_token",
        "authorization_token",
        "authentication_token",
        "token",
        "id_token",
        "jwt",
    ):
        val = data.get(key)
        if isinstance(val, str) and val:
            return val
    for nested_key in ("data", "result", "auth", "session"):
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            tok = _extract_token(nested)
            if tok:
                return tok
    return None


class TwinklyCloudClient:
    """Client for Twinkly Cloud (/v2/auth, /v2/devices, /v2/objects, effects) & LAN discovery."""

    def __init__(self, session: aiohttp.ClientSession | None = None) -> None:
        """Initialize the cloud client."""
        self._session = session
        self._owns_session = session is None
        self._token: str | None = None

    @property
    def token(self) -> str | None:
        """Return the current cloud bearer token (if authenticated)."""
        return self._token

    def set_token(self, token: str | None) -> None:
        """Inject a previously persisted cloud bearer token."""
        self._token = token or None

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0)
            )
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        """Close the HTTP session if owned by this client."""
        if self._owns_session and self._session and not self._session.closed:
            await self._session.close()

    async def login(self, email: str, password: str) -> bool:
        """Authenticate against https://api.twinkly.com/v2/auth using username + password."""
        if not email or not password:
            return False
        session = await self._ensure_session()

        try:
            async with session.post(
                f"{TWINKLY_CLOUD_BASE}/auth",
                json={"username": email, "password": password},
                headers={"Accept": "application/json"},
                timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0),
            ) as resp:
                if resp.status in (200, 201):
                    data = await resp.json(content_type=None)
                    token = _extract_token(data)
                    if token:
                        self._token = token
                        return True
                else:
                    _LOGGER.debug(
                        "Twinkly Cloud /v2/auth returned HTTP %s", resp.status
                    )
        except Exception as err:
            _LOGGER.debug("Twinkly cloud /v2/auth error: %s", err)
        return False

    async def fetch_cloud_inventory(self) -> dict[str, Any]:
        """Fetch /v2/devices, /v2/objects, and /v2/users/me concurrently."""
        if not self._token:
            return {}
        session = await self._ensure_session()
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }
        inventory: dict[str, list[dict[str, Any]]] = {
            "devices": [],
            "objects": [],
            "profile": [],
        }

        async def _fetch_endpoint(bucket: str, path: str) -> None:
            try:
                async with session.get(
                    f"{TWINKLY_CLOUD_BASE}{path}",
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        if isinstance(data, list):
                            inventory[bucket].extend(
                                [x for x in data if isinstance(x, dict)]
                            )
                        elif isinstance(data, dict):
                            found_list = False
                            for k in dict.fromkeys(
                                (bucket, "data", "items", "devices", "objects")
                            ):
                                sub = data.get(k)
                                if isinstance(sub, list):
                                    inventory[bucket].extend(
                                        [x for x in sub if isinstance(x, dict)]
                                    )
                                    found_list = True
                                    break
                            if not found_list:
                                inventory[bucket].append(data)
            except Exception as err:
                _LOGGER.debug("Cloud GET %s failed: %s", path, err)

        await asyncio.gather(
            _fetch_endpoint("devices", "/devices"),
            _fetch_endpoint("objects", "/objects"),
            _fetch_endpoint("profile", "/users/me"),
        )
        return inventory

    async def fetch_cloud_effects_catalog(self) -> dict[str, Any]:
        """Probe Twinkly Cloud v2 endpoints and normalize any available effects, packs, and scenes."""
        synced_at = datetime.now(timezone.utc).isoformat()
        if not self._token:
            return {
                "authenticated": False,
                "cloud_effects": [],
                "cloud_packs": [],
                "cloud_scenes": [],
                "synced_at": synced_at,
                "diagnostics": {"endpoints_probed": {}},
            }

        session = await self._ensure_session()
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }
        candidates: tuple[tuple[str, str], ...] = (
            ("effects", "/effects"),
            ("packs", "/effects/packs"),
            ("packs_alt", "/packs"),
            ("movies", "/movies"),
            ("user_effects", "/users/me/effects"),
            ("user_movies", "/users/me/movies"),
            ("scenes", "/scenes"),
            ("objects", "/objects"),
        )
        probed_status: dict[str, int] = {}
        payloads: dict[str, Any] = {}

        async def _probe(key: str, path: str) -> None:
            try:
                async with session.get(
                    f"{TWINKLY_CLOUD_BASE}{path}",
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0),
                ) as resp:
                    probed_status[path] = resp.status
                    if resp.status == 200:
                        payloads[key] = await resp.json(content_type=None)
            except Exception as err:
                probed_status[path] = 0
                _LOGGER.debug("Cloud catalog probe GET %s failed: %s", path, err)

        await asyncio.gather(*(_probe(k, p) for k, p in candidates))

        def _extract_list(raw: Any) -> list[dict[str, Any]]:
            if isinstance(raw, list):
                return [x for x in raw if isinstance(x, dict)]
            if isinstance(raw, dict):
                for key in ("effects", "movies", "packs", "scenes", "items", "data", "objects"):
                    sub = raw.get(key)
                    if isinstance(sub, list):
                        return [x for x in sub if isinstance(x, dict)]
            return []

        cloud_effects: list[dict[str, Any]] = []
        seen_eff_ids: set[str] = set()
        for bucket in ("effects", "movies", "user_effects", "user_movies"):
            for item in _extract_list(payloads.get(bucket)):
                raw_id = str(
                    item.get("id")
                    or item.get("uuid")
                    or item.get("unique_id")
                    or item.get("uniqueId")
                    or ""
                ).strip()
                if not raw_id:
                    continue
                eff_id = f"cloud_{raw_id}"
                if eff_id in seen_eff_ids:
                    continue
                seen_eff_ids.add(eff_id)
                name = str(item.get("name") or item.get("title") or f"Cloud Effect {raw_id[:6]}")
                raw_tags = item.get("tags") or item.get("categories") or []
                if isinstance(raw_tags, str):
                    tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
                elif isinstance(raw_tags, list):
                    tags = [
                        str(t.get("name") if isinstance(t, dict) else t).strip()
                        for t in raw_tags
                        if t
                    ]
                else:
                    tags = []
                cat = str(item.get("category") or (tags[0] if tags else "Cloud"))
                preview_url = str(
                    item.get("preview_url")
                    or item.get("previewUrl")
                    or item.get("thumbnail")
                    or item.get("image")
                    or item.get("icon")
                    or ""
                )
                created = str(
                    item.get("created") or item.get("created_at") or item.get("updated") or synced_at
                )[:10]
                pack_id = item.get("pack_id") or item.get("packId")
                preset = _guess_preset_for_cloud_effect(name, tags)
                cloud_effects.append(
                    {
                        "id": eff_id,
                        "name": name,
                        "category": cat,
                        "preset": preset,
                        "tags": tags or ["Ambience"],
                        "pack_id": f"cloud_pack_{pack_id}" if pack_id else None,
                        "created_at": created,
                        "compatibility": ["all"],
                        "source": "cloud",
                        "preview_url": preview_url if preview_url.startswith(("http://", "https://")) else "",
                        "fps": int(item.get("fps") or 22),
                        "duration": float(item.get("duration") or 6.0),
                        "params": {
                            "speed": 1.0,
                            "scale": 1.0,
                            "primary_color": "#ff007f",
                            "secondary_color": "#00e5ff",
                            "tertiary_color": "#7c00ff",
                        },
                        "description": str(
                            item.get("description") or "Эффект синхронизирован из облака Twinkly"
                        ),
                    }
                )

        cloud_packs: list[dict[str, Any]] = []
        seen_pack_ids: set[str] = set()
        for bucket in ("packs", "packs_alt"):
            for item in _extract_list(payloads.get(bucket)):
                raw_pid = str(item.get("id") or item.get("uuid") or "").strip()
                if not raw_pid:
                    continue
                pid = f"cloud_pack_{raw_pid}"
                if pid in seen_pack_ids:
                    continue
                seen_pack_ids.add(pid)
                raw_eids = item.get("effect_ids") or item.get("effects") or []
                eids: list[str] = []
                if isinstance(raw_eids, list):
                    for e in raw_eids:
                        if isinstance(e, dict):
                            eid = e.get("id") or e.get("uuid")
                            if eid:
                                eids.append(f"cloud_{eid}")
                        elif e:
                            eids.append(f"cloud_{e}")
                cloud_packs.append(
                    {
                        "id": pid,
                        "name": str(item.get("name") or item.get("title") or "Cloud Pack"),
                        "category": str(item.get("category") or "Cloud"),
                        "description": str(item.get("description") or "Набор из облака Twinkly"),
                        "accent_gradient": "linear-gradient(135deg, #1e1b4b 0%, #6366f1 55%, #ec4899 100%)",
                        "effect_ids": eids,
                        "source": "cloud",
                    }
                )

        cloud_scenes: list[dict[str, Any]] = []
        for item in _extract_list(payloads.get("scenes")):
            sname = str(item.get("name") or item.get("title") or "").strip()
            if sname:
                cloud_scenes.append(
                    {
                        "id": str(item.get("id") or item.get("uuid") or sname),
                        "name": sname,
                        "source": "cloud",
                    }
                )

        # If auth token was rejected on every single endpoint with 401/403
        non_zero = [s for s in probed_status.values() if s > 0]
        auth_ok = bool(not non_zero or any(s not in (401, 403) for s in non_zero))

        return {
            "authenticated": auth_ok,
            "cloud_effects": cloud_effects,
            "cloud_packs": cloud_packs,
            "cloud_scenes": cloud_scenes,
            "synced_at": synced_at,
            "diagnostics": {
                "endpoints_probed": probed_status,
                "found_effects": len(cloud_effects),
                "found_packs": len(cloud_packs),
                "found_scenes": len(cloud_scenes),
            },
        }

    async def _async_cloud_flow(
        self, email: str, password: str
    ) -> tuple[bool, dict[str, Any]]:
        """Run cloud login + inventory fetch concurrently with LAN discovery."""
        if not email or not password:
            return False, {}
        ok = await self.login(email, password)
        if not ok:
            return False, {}
        inv = await self.fetch_cloud_inventory()
        return True, inv

    @staticmethod
    def _parse_cloud_records(
        cloud_inv: dict[str, Any],
    ) -> tuple[list[DiscoveredTwinklyDevice], dict[str, str], set[str]]:
        """Parse cloud /v2/devices and /v2/objects into DiscoveredTwinklyDevice list."""
        cloud_devices: list[DiscoveredTwinklyDevice] = []
        compositions: dict[str, str] = {}
        scenes_set: set[str] = set()

        raw_devices: list[dict[str, Any]] = [
            d for d in cloud_inv.get("devices", []) if isinstance(d, dict)
        ]
        device_to_comp: dict[str, tuple[str, str, str]] = {}
        obj_created_by_name: dict[str, str] = {}
        for obj in cloud_inv.get("objects", []):
            if not isinstance(obj, dict):
                continue
            obj_id = str(obj.get("id") or obj.get("uuid") or obj.get("uid") or "")
            obj_name = str(obj.get("name") or obj.get("title") or "")
            obj_created = str(obj.get("created") or "")
            if obj_name and obj_created:
                obj_created_by_name[obj_name] = obj_created
            scene = str(
                obj.get("scene")
                or obj.get("room")
                or obj.get("environment")
                or obj.get("location")
                or ""
            )
            if scene:
                scenes_set.add(scene)

            sub_devs = (
                obj.get("devices")
                or obj.get("controllers")
                or obj.get("members")
                or obj.get("items")
                or []
            )
            if isinstance(sub_devs, list) and len(sub_devs) > 1 and obj_name:
                gid = obj_id or obj_name
                compositions[gid] = obj_name
                for sd in sub_devs:
                    if isinstance(sd, dict):
                        smac = _normalize_mac(
                            str(sd.get("mac") or sd.get("hw_address") or "")
                        )
                        suuid = str(sd.get("uuid") or sd.get("id") or "")
                        if smac:
                            device_to_comp[smac] = (gid, obj_name, scene)
                        if suuid:
                            device_to_comp[suuid] = (gid, obj_name, scene)
                    elif isinstance(sd, str):
                        device_to_comp[sd.lower()] = (gid, obj_name, scene)

            if isinstance(sub_devs, list):
                for sd in sub_devs:
                    if isinstance(sd, dict):
                        raw_devices.append(sd)
            elif obj.get("mac") or obj.get("product_code") or obj.get("hw_address"):
                raw_devices.append(obj)

        for prof in cloud_inv.get("profile", []):
            if isinstance(prof, dict):
                for key in ("devices", "music_devices", "dongles", "objects"):
                    arr = prof.get(key)
                    if isinstance(arr, list):
                        for item in arr:
                            if isinstance(item, dict):
                                raw_devices.append(item)

        seen_keys: set[str] = set()
        for cdev in raw_devices:
            if not isinstance(cdev, dict):
                continue
            if (
                cdev.get("deleted")
                or cdev.get("is_deleted")
                or cdev.get("archived")
                or cdev.get("disabled") is True
            ):
                continue
            mac = _normalize_mac(
                str(
                    cdev.get("mac")
                    or cdev.get("hw_address")
                    or cdev.get("mac_address")
                    or ""
                )
            )
            uid = str(
                cdev.get("uniqueId")
                or cdev.get("uuid")
                or cdev.get("id")
                or cdev.get("uid")
                or ""
            )
            key = mac or uid.lower()
            if not key or key in seen_keys:
                continue

            pcode = str(
                cdev.get("productCode")
                or cdev.get("product_code")
                or cdev.get("model")
                or cdev.get("type")
                or cdev.get("device_type")
                or ""
            )
            is_music = (
                pcode.upper().startswith("TMD")
                or "music" in pcode.lower()
                or cdev.get("family") == 5
                or str(cdev.get("fw_family", "")).upper() == "M"
                or "music" in str(cdev.get("name", "")).lower()
            )
            if is_music and not pcode:
                pcode = "TMD01USB"

            name = str(
                cdev.get("name")
                or cdev.get("device_name")
                or ("Twinkly Music" if is_music else "Twinkly")
            )

            dev_updated = str(cdev.get("updated") or "")
            obj_created = obj_created_by_name.get(name, "")
            if (
                not is_music
                and dev_updated
                and obj_created
                and dev_updated[:10] < obj_created[:10]
            ):
                continue

            seen_keys.add(key)

            leds = int(
                cdev.get("ledCount")
                or cdev.get("number_of_led")
                or cdev.get("led_count")
                or cdev.get("leds")
                or 0
            )
            profile = (
                "MUSIC"
                if is_music
                else str(
                    cdev.get("ledProfile") or cdev.get("led_profile") or "RGB"
                ).upper()
            )
            fw_ver = str(cdev.get("firmware") or cdev.get("fw_version") or "")
            host_ip = str(
                cdev.get("ip")
                or cdev.get("local_ip")
                or cdev.get("ip_address")
                or cdev.get("host")
                or ""
            )
            scene = str(
                cdev.get("scene")
                or cdev.get("room")
                or cdev.get("installation_name")
                or ""
            )
            group_uid = str(cdev.get("group_uid") or cdev.get("group_id") or "")
            comp_name = str(cdev.get("group_name") or "")
            sync_mode = str(cdev.get("sync_mode") or cdev.get("role") or "none").lower()

            comp_info = device_to_comp.get(mac) or device_to_comp.get(uid)
            if comp_info:
                group_uid = group_uid or comp_info[0]
                comp_name = comp_name or comp_info[1]
                scene = scene or comp_info[2]

            if scene:
                scenes_set.add(scene)
            if group_uid and comp_name:
                compositions[group_uid] = comp_name

            cloud_devices.append(
                DiscoveredTwinklyDevice(
                    host=host_ip,
                    name=name,
                    mac=mac,
                    uuid=uid,
                    product_code=pcode,
                    number_of_led=leds,
                    led_profile=profile,
                    fw_version=fw_ver,
                    sync_mode=sync_mode,
                    group_uid=group_uid,
                    scene_name=scene,
                    composition_name=comp_name,
                    source="cloud",
                    online=bool(is_music and host_ip),
                )
            )

        return cloud_devices, compositions, scenes_set

    async def async_discover_account_and_lan(
        self,
        email: str = "",
        password: str = "",
        extra_hosts: list[str] | None = None,
    ) -> CloudAccountResult:
        """Concurrently run Cloud sync (/v2/auth, /v2/devices, /v2/objects) and LAN UDP 5555 discovery."""
        session = await self._ensure_session()

        (cloud_ok, cloud_inv), lan_devices = await asyncio.gather(
            self._async_cloud_flow(email, password),
            async_discover_twinkly_devices(
                session=session,
                extra_hosts=extra_hosts,
                timeout=1.4,
            ),
        )

        cloud_devices, compositions, scenes_set = self._parse_cloud_records(cloud_inv)

        lan_by_mac: dict[str, DiscoveredTwinklyDevice] = {}
        lan_by_uuid: dict[str, DiscoveredTwinklyDevice] = {}
        for ldev in lan_devices:
            if ldev.mac:
                lan_by_mac[_normalize_mac(ldev.mac)] = ldev
            if ldev.uuid:
                lan_by_uuid[ldev.uuid.lower()] = ldev

        final_cloud_devices: list[DiscoveredTwinklyDevice] = []
        matched_lan_ids: set[str] = set()

        for cdev in cloud_devices:
            matched_lan = (
                lan_by_mac.get(_normalize_mac(cdev.mac))
                if cdev.mac
                else None
            ) or (lan_by_uuid.get(cdev.uuid.lower()) if cdev.uuid else None)

            if matched_lan:
                matched_lan_ids.add(matched_lan.unique_id)
                matched_lan.source = "cloud+lan"
                matched_lan.online = True
                if cdev.name and matched_lan.name in ("Twinkly", ""):
                    matched_lan.name = cdev.name
                if cdev.scene_name:
                    matched_lan.scene_name = cdev.scene_name
                if cdev.composition_name:
                    matched_lan.composition_name = cdev.composition_name
                if cdev.group_uid and not matched_lan.group_uid:
                    matched_lan.group_uid = cdev.group_uid
                final_cloud_devices.append(matched_lan)
            else:
                if cdev.host and not cdev.is_music_dongle:
                    probed = await async_probe_discovered_host(
                        cdev.host, session=session, fallback_name=cdev.name
                    )
                    if probed:
                        probed.source = "cloud+lan"
                        probed.online = True
                        probed.scene_name = cdev.scene_name
                        probed.composition_name = cdev.composition_name
                        matched_lan_ids.add(probed.unique_id)
                        final_cloud_devices.append(probed)
                        continue
                    cdev.online = False
                final_cloud_devices.append(cdev)

        lan_only_devices = [
            ldev for ldev in lan_devices if ldev.unique_id not in matched_lan_ids
        ]
        merged_devices = final_cloud_devices + lan_only_devices

        master_names_by_group: dict[str, str] = {}
        for dev in merged_devices:
            if dev.sync_mode == "master" and dev.group_uid:
                master_names_by_group[dev.group_uid] = dev.name

        for dev in merged_devices:
            if dev.group_uid:
                comp_name = compositions.get(
                    dev.group_uid,
                    master_names_by_group.get(
                        dev.group_uid, f"Группа {dev.group_uid[:6]}"
                    ),
                )
                dev.composition_name = comp_name
                compositions[dev.group_uid] = comp_name

        return CloudAccountResult(
            authenticated=cloud_ok,
            email=email,
            devices=merged_devices,
            cloud_devices=final_cloud_devices,
            lan_only_devices=lan_only_devices,
            scenes=sorted(scenes_set),
            compositions=compositions,
        )

    async def get_gallery_catalog(self) -> list[dict[str, Any]]:
        """Return curated effect gallery templates ready for 2D/3D compilation."""
        return list(CURATED_GALLERY_TEMPLATES)

    async def get_effect_packs(self) -> list[dict[str, Any]]:
        """Return curated effect packs."""
        return list(CURATED_EFFECT_PACKS)
