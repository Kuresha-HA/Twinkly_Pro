"""Twinkly Cloud account sync, deep catalog discovery, effect packs, and 80+ gallery catalog."""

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

TWINKLY_CLOUD_ORIGIN = "https://api.twinkly.com"
TWINKLY_CLOUD_BASE = f"{TWINKLY_CLOUD_ORIGIN}/v2"
_CLOUD_USER_AGENT = "Twinkly/3.22.0 (iOS; HomeAssistant TwinklyPro)"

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
    fps: int = 24,
    duration: float = 6.0,
    speed: float = 1.0,
    scale: float = 1.0,
    pack_id: str | None = None,
    compatibility: list[str] | None = None,
    render_style: str = "hd_shader",
    preview_res: int = 96,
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
        "render_style": render_style,
        "preview_res": preview_res,
        "preview_url": "",
        "video_url": "",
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


# 80 curated templates matching the user's "Twinkly FX" mobile app video
CURATED_GALLERY_TEMPLATES: list[dict[str, Any]] = [
    # --- Core classics & top rows from video (15) ---
    _tpl(
        "gallery_snow", "Snow", "Christmas", "snow",
        ["Christmas", "Ambience", "3D"], "2022-01-01",
        "Мягкий зимний снегопад с мерцающими снежинками",
        "#e0f2fe", "#93c5fd", "#1e3a8a",
        speed=0.9, pack_id="pack_frozen", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_rainbow_spiral", "Rainbow", "Classic", "rainbow_wave",
        ["Art", "3D", "Celebration"], "2022-01-02",
        "Плавная 3D радужная волна по реальным координатам диодов",
        "#ff0055", "#00ffcc", "#ffcc00",
        scale=1.2, pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_snake", "Snake", "Gaming", "snake",
        ["Pixelart", "Gaming", "8X8", "16X16"], "2022-01-03",
        "Динамичные бегущие полосы в стиле ретро-змейки",
        "#2563eb", "#fef3c7", "#00f0ff",
        speed=1.1, scale=1.1, pack_id="pack_gaming", render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_bright_twinkle", "Bright Twinkle", "Ambience", "bright_twinkle",
        ["Ambience", "Christmas", "Celebration"], "2022-01-04",
        "Яркое праздничное мерцание белыми и неоновыми искрами",
        "#d946ef", "#fef08a", "#ffffff",
        pack_id="pack_christmas", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_fireworks", "Fireworks", "Celebration", "fireworks",
        ["Celebration", "2025", "3D"], "2022-01-05",
        "Яркие залпы праздничного салюта с рассыпающимися искрами",
        "#f43f5e", "#facc15", "#38bdf8",
        fps=26, speed=1.1, pack_id="pack_celebration",
    ),
    _tpl(
        "gallery_candy_cane", "Candy Cane", "Christmas", "candy_cane",
        ["Christmas", "Art", "16X16"], "2022-01-06",
        "Классические красно-белые диагональные карамельные полосы",
        "#ef4444", "#ffffff", "#dc2626",
        speed=0.9, pack_id="pack_christmas", render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_fine_sparkles", "Sparkles", "Ambience", "fine_sparkles",
        ["Ambience", "Christmas", "3D"], "2022-01-07",
        "Тонкое россыпное мерцание мелких золотых и белых точек",
        "#fde68a", "#ffffff", "#38bdf8",
        pack_id="pack_ambience", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_horizontal_flag", "Horizontal Flag", "Celebration", "horizontal_flag",
        ["Celebration", "Art", "16X16"], "2022-01-08",
        "Развевающиеся горизонтальные полосы флага",
        "#ef4444", "#ffffff", "#2563eb",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_vertical_flag", "Vertical Flag", "Celebration", "vertical_flag",
        ["Celebration", "Art", "16X16"], "2022-01-09",
        "Развевающиеся вертикальные полосы флага",
        "#0057b7", "#ffd700", "#1e3a8a",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_waves", "Waves", "Ambience", "waves",
        ["Ambience", "Art", "3D"], "2022-01-10",
        "Плавные многослойные волны океана",
        "#0284c7", "#38bdf8", "#0f172a",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_up_down", "UpDown", "Art", "up_down",
        ["Art", "3D", "Celebration"], "2022-01-11",
        "Вертикальный бегущий градиент вверх и вниз",
        "#ff007f", "#7c3aed", "#00e5ff",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_diagonal_stripes", "Diagonal", "Art", "diagonal_stripes",
        ["Art", "Celebration", "24X24"], "2022-01-12",
        "Трёхцветные контрастные диагональные полосы",
        "#ec4899", "#06b6d4", "#facc15",
        pack_id="pack_video_fx", render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_sunset_horizon", "Sunset", "Ambience", "gradient_flow",
        ["Ambience", "Art"], "2022-01-13",
        "Мягкий перетекающий закатный градиент из трёх цветов",
        "#ff1e56", "#ffac41", "#6a0572",
        duration=7.0, speed=0.85, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_vintage", "Vintage", "Ambience", "gradient_flow",
        ["Ambience", "Christmas", "Advent"], "2022-01-14",
        "Тёплая винтажная палитра старых ёлочных лампочек",
        "#f59e0b", "#d97706", "#b45309",
        speed=0.65, pack_id="pack_christmas",
    ),
    _tpl(
        "gallery_glow", "Glow", "Ambience", "pulse",
        ["Ambience", "Art"], "2022-01-15",
        "Мягкое дышащее свечение с тёпло-розовыми переходами",
        "#fb7185", "#a855f7", "#38bdf8",
        speed=0.7, pack_id="pack_ambience",
    ),
    # --- Video-observed color washes & FX (20) ---
    _tpl(
        "gallery_moving_blend", "Moving Blend", "Art", "gradient_flow",
        ["Art", "Ambience", "3D"], "2022-02-01",
        "Плавное смешивание неоновых потоков",
        "#06b6d4", "#ec4899", "#facc15",
        speed=0.95, scale=1.4, pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_eclipse", "Eclipse", "Art", "eclipse",
        ["Art", "3D", "Ambience"], "2022-02-02",
        "Солнечное затмение с короной света",
        "#f59e0b", "#fb7185", "#090418",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_cool_sky", "Cool Sky", "Ambience", "waves",
        ["Ambience", "Art"], "2022-02-03",
        "Прохладные голубые и мятные небесные переливы",
        "#0ea5e9", "#67e8f9", "#1e3a8a",
        speed=0.75, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_peachy", "Peachy", "Ambience", "gradient_flow",
        ["Ambience", "Art"], "2022-02-04",
        "Персиково-коралловый тёплый градиент",
        "#fb923c", "#fda4af", "#fde047",
        speed=0.8, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_24k_future", "24K Future", "10Years", "anniversary_gold",
        ["10Years", "Celebration", "Art", "2025"], "2022-02-05",
        "Футуристическое 24-каратное золото с блеском",
        "#facc15", "#f59e0b", "#451a03",
        pack_id="pack_10years",
    ),
    _tpl(
        "gallery_paradise", "Paradise", "Ambience", "ocean_caustics",
        ["Ambience", "Art", "Celebration"], "2022-02-06",
        "Тропические бирюзовые и коралловые блики",
        "#06b6d4", "#34d399", "#f472b6",
        speed=0.9, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_bliss", "Bliss", "Ambience", "pulse",
        ["Ambience", "Art"], "2022-02-07",
        "Спокойная пастельная гармония",
        "#c084fc", "#67e8f9", "#fbcfe8",
        speed=0.65, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_cotton_candy", "Cotton Candy", "Ambience", "waves",
        ["Ambience", "Art", "Celebration"], "2022-02-08",
        "Сахарная вата: нежный розовый и голубой поток",
        "#f472b6", "#60a5fa", "#fde68a",
        speed=0.85, pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_flare", "Flare", "Art", "eclipse",
        ["Art", "3D", "Celebration"], "2022-02-09",
        "Яркая солнечная вспышка из центра",
        "#fef08a", "#fb923c", "#dc2626",
        speed=1.15, pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_night_sky", "Night Sky", "Ambience", "fine_sparkles",
        ["Ambience", "3D", "Christmas"], "2022-02-10",
        "Глубокое ночное небо с редкими мерцающими звёздами",
        "#93c5fd", "#e0f2fe", "#090d24",
        speed=0.6, pack_id="pack_ambience", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_rainbow_stripes", "Rainbow Stripes", "Art", "diagonal_stripes",
        ["Art", "Celebration", "24X24"], "2022-02-11",
        "Контрастные движущиеся радужные полосы",
        "#ff0055", "#22c55e", "#3b82f6",
        scale=1.5, speed=1.1, pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_tartan", "Tartan", "Christmas", "tartan",
        ["Christmas", "Art", "16X16"], "2022-02-12",
        "Шотландская праздничная клетка тартан",
        "#dc2626", "#15803d", "#facc15",
        pack_id="pack_christmas", render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_pulse", "Pulse", "Art", "pulse",
        ["Art", "Celebration", "Music"], "2022-02-13",
        "Энергичные пульсирующие волны света",
        "#ff007f", "#00f0ff", "#1e1b4b",
        speed=1.25, pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_shooting_star", "Shooting Star", "Ambience", "shooting_star",
        ["Ambience", "Christmas", "3D"], "2022-02-14",
        "Падающие звёзды с яркими хвостами",
        "#fef08a", "#93c5fd", "#090b1a",
        pack_id="pack_video_fx", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_sliding_doors", "Sliding Doors", "Art", "sliding_doors",
        ["Art", "Gaming", "24X24"], "2022-02-15",
        "Раздвигающиеся симметричные створки света",
        "#ec4899", "#06b6d4", "#0f172a",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_twister", "Twister", "3D", "twister",
        ["3D", "Art", "Celebration"], "2022-02-16",
        "Закручивающийся цветной вихрь-твистер",
        "#a855f7", "#38bdf8", "#facc15",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_heart_mirror", "Heart Mirror", "Celebration", "heart_mirror",
        ["Celebration", "Art", "Pixelart"], "2022-02-17",
        "Зеркально пульсирующее сердце из центра",
        "#f43f5e", "#fda4af", "#2e0820",
        pack_id="pack_pixelart",
    ),
    _tpl(
        "gallery_lightnings", "Lightnings", "Halloween", "lightnings",
        ["Halloween", "Gaming", "3D"], "2022-02-18",
        "Грозовые вспышки молний на тёмном небе",
        "#e0f2fe", "#7c3aed", "#090616",
        speed=1.35, pack_id="pack_halloween",
    ),
    _tpl(
        "gallery_kaleido_spin", "Kaleido Spin", "3D", "kaleido_spin",
        ["3D", "Art", "Celebration"], "2022-02-19",
        "Вращающийся симметричный калейдоскоп",
        "#ff007f", "#00f5d4", "#fee440",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_comet", "Comet", "Ambience", "comet",
        ["Ambience", "3D", "Celebration"], "2022-02-20",
        "Быстрая комета со светящимся шлейфом",
        "#38bdf8", "#e0f2fe", "#1e1b4b",
        pack_id="pack_video_fx",
    ),
    # --- More video FX & classic solid hues (16) ---
    _tpl(
        "gallery_pinwheel", "Pinwheel", "Celebration", "pinwheel",
        ["Celebration", "Art", "3D"], "2022-03-01",
        "Вращающаяся радужная вертушка",
        "#f43f5e", "#06b6d4", "#facc15",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_cyclone", "Cyclone", "3D", "cyclone",
        ["3D", "Art", "Gaming"], "2022-03-02",
        "Спиральный неоновый циклон",
        "#8b5cf6", "#06b6d4", "#ec4899",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_inferno", "Inferno", "Ambience", "fire_flame",
        ["Ambience", "Halloween", "3D"], "2022-03-03",
        "Интенсивное огненное пламя инферно",
        "#ef4444", "#f97316", "#fef08a",
        speed=1.45, scale=1.4, pack_id="pack_halloween",
    ),
    _tpl(
        "gallery_hypnosis", "Hypnosis", "Art", "hypnosis",
        ["Art", "Gaming", "3D"], "2022-03-04",
        "Гипнотические концентрические кольца",
        "#a855f7", "#22d3ee", "#0d061f",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_checkered_flag", "Checkered Flag", "Gaming", "checkered_flag",
        ["Gaming", "Pixelart", "16X16"], "2022-03-05",
        "Гоночный шахматный флаг",
        "#ffffff", "#111827", "#ef4444",
        pack_id="pack_gaming", render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_scanner", "Scanner", "Gaming", "scanner",
        ["Gaming", "Art", "16X16"], "2022-03-06",
        "Лазерный сканер с затухающим следом",
        "#ef4444", "#ff5e3a", "#12040a",
        pack_id="pack_gaming",
    ),
    _tpl(
        "gallery_snowstorm", "Snowstorm", "Frozen", "snow",
        ["Christmas", "Ambience", "3D"], "2022-03-07",
        "Густая зимняя метель",
        "#f0f9ff", "#7dd3fc", "#0c4a6e",
        speed=1.65, scale=1.6, pack_id="pack_frozen", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_cosmic_waves", "Cosmic Waves", "3D", "waves",
        ["3D", "Art", "Ambience"], "2022-03-08",
        "Космические фиолетово-лазурные волны",
        "#7c3aed", "#ec4899", "#06b6d4",
        scale=1.5, speed=1.1, pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_ukraine_flag", "Ukraine Flag", "Celebration", "horizontal_flag",
        ["Celebration", "Art", "16X16"], "2022-03-09",
        "Сине-жёлтый развевающийся флаг",
        "#0057b7", "#0057b7", "#ffd700",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_ukraine_updown", "Ukraine UpDown", "Celebration", "up_down",
        ["Celebration", "Art"], "2022-03-10",
        "Сине-жёлтый вертикальный перелив",
        "#0057b7", "#ffd700", "#0057b7",
        pack_id="pack_video_fx",
    ),
    _tpl(
        "gallery_xmas_present", "Christmas present effect", "Christmas", "fine_sparkles",
        ["Christmas", "3D", "Ambience"], "2022-03-11",
        "Тонкая россыпь праздничных микро-диодов на тёмном фоне",
        "#ef4444", "#22c55e", "#facc15",
        speed=0.95, pack_id="pack_christmas", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_vintage_sparkly_tree", "vintage color sparkly tree", "Christmas", "fine_sparkles",
        ["Christmas", "Ambience", "3D"], "2022-03-12",
        "Винтажная цветная россыпь огней для 3D-ёлки",
        "#fbbf24", "#f43f5e", "#34d399",
        speed=0.8, pack_id="pack_christmas", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_emerald", "Emerald", "Ambience", "pulse",
        ["Ambience", "Christmas", "Art"], "2022-03-13",
        "Благородное изумрудное сияние",
        "#10b981", "#059669", "#064e3b",
        speed=0.55, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_crimson", "Crimson", "Ambience", "pulse",
        ["Ambience", "Christmas", "Art"], "2022-03-14",
        "Глубокий карминовый свет",
        "#dc2626", "#991b1b", "#450a0a",
        speed=0.55, pack_id="pack_christmas",
    ),
    _tpl(
        "gallery_sapphire", "Sapphire", "Ambience", "pulse",
        ["Ambience", "Art"], "2022-03-15",
        "Холодный сапфировый бархат",
        "#2563eb", "#1d4ed8", "#172554",
        speed=0.55, pack_id="pack_frozen",
    ),
    _tpl(
        "gallery_amber", "Amber", "Ambience", "pulse",
        ["Ambience", "Advent", "Art"], "2022-03-16",
        "Мягкое янтарное свечение",
        "#f59e0b", "#d97706", "#78350f",
        speed=0.55, pack_id="pack_ambience",
    ),
    # --- Previous curated templates (29) ---
    _tpl(
        "gallery_frozen_ice", "Frozen Crystals", "Frozen", "frozen_ice",
        ["Christmas", "Ambience", "3D", "2025"], "2025-01-05",
        "Ледяные кристаллы с глубоким сапфировым и ледяным сиянием",
        "#38bdf8", "#e0f2fe", "#1e3a8a",
        fps=22, duration=7.0, speed=0.85, pack_id="pack_frozen",
    ),
    _tpl(
        "gallery_glacier_waves", "Glacier Waves", "Frozen", "glacier_waves",
        ["Ambience", "Art", "3D"], "2024-12-10",
        "Плавные волны северных ледников",
        "#0284c7", "#bae6fd", "#0f172a",
        fps=20, duration=7.0, speed=0.75, pack_id="pack_frozen",
    ),
    _tpl(
        "gallery_diamond_snow", "Diamond Starlight", "Frozen", "sparkle_twinkle",
        ["Christmas", "Ambience", "2024"], "2024-01-08",
        "Глубокое сапфировое небо с яркими алмазными искрами",
        "#1e3a8a", "#ffffff", "#93c5fd",
        pack_id="pack_frozen", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_christmas_tree", "Christmas Tree", "Christmas", "christmas_tree",
        ["Christmas", "3D", "2024"], "2024-11-28",
        "Зелёная хвоя с разноцветными игрушками и золотой звездой",
        "#15803d", "#facc15", "#dc2626",
        fps=20, speed=0.9, pack_id="pack_christmas",
        compatibility=["string", "curtain", "all"], render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_advent_candles", "Advent Candles", "Advent", "advent_candles",
        ["Advent", "Christmas", "Ambience"], "2024-12-01",
        "Четыре тёплые мерцающие свечи Адвента",
        "#fbbf24", "#f97316", "#7c2d12",
        fps=22, pack_id="pack_christmas", compatibility=["curtain", "matrix", "all"],
    ),
    _tpl(
        "gallery_cozy_hearth", "Fire", "Christmas", "fire_flame",
        ["Ambience", "Christmas", "Advent"], "2022-11-10",
        "Живое тёплое пламя камина снизу вверх",
        "#ff4500", "#ffa500", "#ffd700",
        fps=25, speed=1.1, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_gold_champagne", "Gold & Champagne", "10Years", "sparkle_twinkle",
        ["10Years", "Celebration", "Ambience", "2025"], "2025-01-01",
        "Тёплое золотое свечение с деликатными брызгами шампанского",
        "#b45309", "#fef08a", "#f59e0b",
        fps=20, speed=0.75, pack_id="pack_10years", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_confetti_party", "Confetti Party", "Celebration", "confetti_party",
        ["Celebration", "2024", "2025"], "2024-12-28",
        "Разноцветное праздничное конфетти в движении",
        "#ec4899", "#22d3ee", "#facc15",
        pack_id="pack_celebration", render_style="fine_particles", preview_res=160,
    ),
    _tpl(
        "gallery_anniversary_gold", "10Years Anniversary", "10Years", "anniversary_gold",
        ["10Years", "Celebration", "Art", "2025"], "2025-02-01",
        "Юбилейная золотая коллекция с благородными переливами",
        "#f59e0b", "#fef08a", "#92400e",
        speed=0.95, pack_id="pack_10years",
    ),
    _tpl(
        "gallery_helix_3d", "3D Double Helix", "3D", "helix_3d",
        ["3D", "Art", "2025"], "2025-02-14",
        "Объёмная двойная спираль, идеально подходящая для 3D-деревьев",
        "#f43f5e", "#06b6d4", "#8b5cf6",
        fps=25, pack_id="pack_celebration",
    ),
    _tpl(
        "gallery_vortex_3d", "RainbowVortex", "3D", "vortex_3d",
        ["3D", "Art", "Celebration"], "2024-08-19",
        "Вращающийся радужный вихрь из центра композиции",
        "#a855f7", "#06b6d4", "#facc15",
        fps=25, speed=1.1, pack_id="pack_celebration",
    ),
    _tpl(
        "gallery_nordic_aurora", "Aurora", "Ambience", "aurora_borealis",
        ["Ambience", "Art", "3D"], "2023-09-20",
        "Северное сияние с изумрудными и фиолетовыми переливами",
        "#00ff88", "#00b8ff", "#7b2cbf",
        fps=20, duration=8.0, speed=0.8, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_ocean_caustics", "Ocean Caustics", "Ambience", "ocean_caustics",
        ["Ambience", "Art", "2024"], "2024-06-15",
        "Блики солнечного света на глубокой океанской воде",
        "#0284c7", "#67e8f9", "#0c4a6e",
        fps=22, duration=7.0, speed=0.9, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_lava_lamp", "Lava Lamp", "Ambience", "lava_lamp",
        ["Ambience", "Art"], "2023-10-05",
        "Плавные светящиеся капли в стиле ретро лава-лампы",
        "#f97316", "#ec4899", "#4c1d95",
        fps=20, duration=8.0, speed=0.7, pack_id="pack_ambience",
    ),
    _tpl(
        "gallery_cyberpunk_plasma", "Plasma", "Gaming", "plasma_2d",
        ["Gaming", "Art", "24X24", "32X32"], "2024-03-14",
        "Неоновая интерференционная 2D/3D плазма в стиле киберпанк",
        "#ff007f", "#00f0ff", "#7000ff",
        fps=25, speed=1.2, scale=1.3, pack_id="pack_gaming",
    ),
    _tpl(
        "gallery_matrix_code", "Digi Rain", "Gaming", "matrix_rain",
        ["Gaming", "Pixelart", "16X16", "32X32"], "2023-08-22",
        "Падающие вертикальные капли цифрового дождя",
        "#00ff41", "#008f11", "#ccffdd",
        fps=25, speed=1.1, pack_id="pack_gaming", render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_neon_grid", "Neon", "Gaming", "neon_grid",
        ["Gaming", "Art", "16X16", "24X24"], "2024-05-01",
        "Неоновая ретровейв-сетка с градиентом заката",
        "#f43f5e", "#06b6d4", "#1e1b4b",
        pack_id="pack_gaming", render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_pixel_heart", "Heart", "Pixelart", "pixel_heart",
        ["Pixelart", "8X8", "16X16", "Celebration"], "2024-02-14",
        "Пульсирующее пиксельное сердце",
        "#f43f5e", "#fbcfe8", "#4c0519",
        fps=20, duration=4.0, pack_id="pack_pixelart",
        compatibility=["matrix", "curtain", "all"], render_style="pixel_matrix", preview_res=16,
    ),
    _tpl(
        "gallery_pixel_arcade", "Invader", "Pixelart", "pixel_arcade",
        ["Pixelart", "Gaming", "8X8", "16X16", "24X24", "32X32"], "2024-04-02",
        "Классический аркадный спрайт с радужной переливкой",
        "#22d3ee", "#facc15", "#7c3aed",
        fps=20, duration=5.0, pack_id="pack_pixelart",
        compatibility=["matrix", "curtain", "all"], render_style="pixel_matrix", preview_res=16,
    ),
    _tpl(
        "gallery_halloween_pumpkin", "Pumpkin", "Halloween", "halloween_pumpkin",
        ["Halloween", "Pixelart", "8X8", "16X16"], "2024-10-20",
        "Тыква Джека с мерцающим пламенем внутри",
        "#f97316", "#facc15", "#2e1065",
        fps=22, duration=5.0, pack_id="pack_halloween",
        compatibility=["matrix", "curtain", "all"], render_style="pixel_matrix", preview_res=16,
    ),
    _tpl(
        "gallery_ghost_wisp", "Ghost", "Halloween", "ghost_wisp",
        ["Halloween", "Ambience"], "2024-10-25",
        "Плавающие изумрудные огоньки на тёмно-фиолетовом фоне",
        "#a7f3d0", "#34d399", "#1e1b4b",
        fps=22, speed=0.9, pack_id="pack_halloween",
    ),
    # --- Music & 3rd-party audio-reactive (8) ---
    _tpl(
        "gallery_party_equalizer", "Club Equalizer Spectrum", "Music", "equalizer_bars",
        ["Music", "Celebration", "Gaming"], "2023-06-01",
        "Вертикальные столбики частотного анализатора с пиковыми точками",
        "#00f5d4", "#f15bb5", "#fee440",
        fps=30, duration=5.0, speed=1.4, pack_id="pack_music",
        render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_music_bpm_pulse", "BPM Hue Pulse (LedFx)", "Music", "music_bpm_pulse",
        ["Music", "Celebration", "2025"], "2025-01-10",
        "Сторонний пресет (LedFx): импульсная смена оттенков в такт BPM",
        "#ec4899", "#06b6d4", "#facc15",
        fps=30, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_vu_center", "Center VU Meter (xled_plus)", "Music", "music_vu_center",
        ["Music", "Gaming", "16X16"], "2025-01-12",
        "Сторонний пресет (xled_plus): симметричный стерео VU-метр из центра",
        "#22c55e", "#facc15", "#ef4444",
        fps=30, duration=5.0, speed=1.3, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_freq_waves", "Frequency Waves (LedFx)", "Music", "music_frequency_waves",
        ["Music", "Ambience", "Art"], "2025-01-14",
        "Сторонний пресет: двойные осциллографические волны частот",
        "#ff007f", "#00f0ff", "#7000ff",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_bass_ripples", "Bass Ripples (LedFx)", "Music", "music_bass_ripples",
        ["Music", "3D", "Celebration"], "2025-01-16",
        "Сторонний пресет: расходящиеся из центра басовые кольца",
        "#a855f7", "#22d3ee", "#f43f5e",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_psychedelica", "Psychedelica", "Music", "music_psychedelica",
        ["Music", "Art", "Celebration"], "2025-01-18",
        "Психоделические частотные вспышки и цветовые интерференции",
        "#ff00aa", "#00ffaa", "#ffaa00",
        fps=30, duration=5.0, speed=1.3, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_red_vertigo", "Red Vertigo", "Music", "music_red_vertigo",
        ["Music", "Art", "Gaming"], "2025-01-20",
        "Энергичные красно-белые вращающиеся спирали в ритм музыки",
        "#ef4444", "#ffffff", "#991b1b",
        fps=30, duration=5.0, speed=1.3, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_dancing_bands", "Dancing Bands", "Music", "music_dancing_bands",
        ["Music", "Celebration", "3D"], "2025-01-22",
        "Танцующие горизонтальные цветовые ленты",
        "#06b6d4", "#ec4899", "#facc15",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
]

CURATED_EFFECT_PACKS: list[dict[str, Any]] = [
    {
        "id": "pack_video_fx",
        "name": "Video Favorites & Kaleidoscope",
        "category": "Art",
        "description": "Топовые эффекты из галереи Twinkly FX: калейдоскоп, волны, вихри, флаги",
        "accent_gradient": "linear-gradient(135deg, #311042 0%, #db2777 50%, #06b6d4 100%)",
        "effect_ids": [
            "gallery_rainbow_spiral",
            "gallery_waves",
            "gallery_kaleido_spin",
            "gallery_pinwheel",
            "gallery_cyclone",
            "gallery_hypnosis",
            "gallery_eclipse",
            "gallery_twister",
            "gallery_comet",
            "gallery_shooting_star",
            "gallery_ukraine_flag",
            "gallery_moving_blend",
        ],
    },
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
            "gallery_snowstorm",
            "gallery_diamond_snow",
            "gallery_sapphire",
        ],
    },
    {
        "id": "pack_christmas",
        "name": "Christmas Classics",
        "category": "Christmas",
        "description": "Традиционные рождественские огни, свечи Адвента, тартан и карамель",
        "accent_gradient": "linear-gradient(135deg, #450a0a 0%, #dc2626 55%, #166534 100%)",
        "effect_ids": [
            "gallery_christmas_tree",
            "gallery_candy_cane",
            "gallery_tartan",
            "gallery_advent_candles",
            "gallery_bright_twinkle",
            "gallery_xmas_present",
            "gallery_vintage_sparkly_tree",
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
            "gallery_pulse",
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
        "description": "Северное сияние, океанские блики, закат, камни и тёплый камин",
        "accent_gradient": "linear-gradient(135deg, #064e3b 0%, #0284c7 55%, #7e22ce 100%)",
        "effect_ids": [
            "gallery_nordic_aurora",
            "gallery_ocean_caustics",
            "gallery_sunset_horizon",
            "gallery_lava_lamp",
            "gallery_cozy_hearth",
            "gallery_emerald",
            "gallery_amber",
        ],
    },
    {
        "id": "pack_gaming",
        "name": "Cyber Gaming",
        "category": "Gaming",
        "description": "Неоновая сетка, плазма, матричный дождь, сканер и ретро-змейка",
        "accent_gradient": "linear-gradient(135deg, #09090b 0%, #7c3aed 55%, #00f0ff 100%)",
        "effect_ids": [
            "gallery_cyberpunk_plasma",
            "gallery_matrix_code",
            "gallery_neon_grid",
            "gallery_snake",
            "gallery_checkered_flag",
            "gallery_scanner",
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
            "gallery_heart_mirror",
            "gallery_pixel_arcade",
            "gallery_snake",
            "gallery_halloween_pumpkin",
        ],
    },
    {
        "id": "pack_halloween",
        "name": "Halloween Night",
        "category": "Halloween",
        "description": "Мистические тыквы, молнии, инферно и блуждающие огоньки",
        "accent_gradient": "linear-gradient(135deg, #2e1065 0%, #ea580c 60%, #facc15 100%)",
        "effect_ids": [
            "gallery_halloween_pumpkin",
            "gallery_ghost_wisp",
            "gallery_lightnings",
            "gallery_inferno",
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
            "gallery_24k_future",
            "gallery_gold_champagne",
            "gallery_bright_twinkle",
        ],
    },
]


def _guess_preset_for_cloud_effect(name: str, tags: list[str]) -> str:
    """Map an arbitrary cloud effect record to the closest local procedural shader preset."""
    blob = f"{name} {' '.join(tags)}".lower()
    mapping: tuple[tuple[tuple[str, ...], str], ...] = (
        (("snowstorm", "blizzard"), "snow"),
        (("snow", "winter"), "snow"),
        (("ice", "frozen", "frost", "crystal"), "frozen_ice"),
        (("glacier", "arctic"), "glacier_waves"),
        (("aurora", "northern", "borealis"), "aurora_borealis"),
        (("firework", "salute", "pyro"), "fireworks"),
        (("inferno", "fire", "flame", "hearth"), "fire_flame"),
        (("advent", "candle"), "advent_candles"),
        (("candy", "cane"), "candy_cane"),
        (("tartan",), "tartan"),
        (("snake", "worm"), "snake"),
        (("matrix", "digi rain", "digital"), "matrix_rain"),
        (("pumpkin", "halloween"), "halloween_pumpkin"),
        (("ghost", "spook"), "ghost_wisp"),
        (("lightning", "storm", "thunder"), "lightnings"),
        (("heart mirror",), "heart_mirror"),
        (("heart", "love", "valentine"), "pixel_heart"),
        (("arcade", "invader", "pacman", "atari", "pong"), "pixel_arcade"),
        (("checkered",), "checkered_flag"),
        (("scanner", "kitt"), "scanner"),
        (("shooting", "meteor"), "shooting_star"),
        (("comet",), "comet"),
        (("kaleido",), "kaleido_spin"),
        (("pinwheel",), "pinwheel"),
        (("cyclone", "swirl"), "cyclone"),
        (("twister",), "twister"),
        (("hypno",), "hypnosis"),
        (("eclipse", "flare"), "eclipse"),
        (("sliding", "doors"), "sliding_doors"),
        (("flag", "ukraine"), "horizontal_flag"),
        (("updown", "up down"), "up_down"),
        (("wave",), "waves"),
        (("pulse", "glow"), "pulse"),
        (("confetti", "party"), "confetti_party"),
        (("ocean", "water", "sea"), "ocean_caustics"),
        (("lava", "lamp"), "lava_lamp"),
        (("grid", "synth", "cyber", "neon"), "neon_grid"),
        (("plasma",), "plasma_2d"),
        (("helix", "spiral"), "helix_3d"),
        (("vortex",), "vortex_3d"),
        (("gold", "champagne", "10years", "24k"), "anniversary_gold"),
        (("tree", "xmas"), "christmas_tree"),
        (("stripe", "diagonal"), "diagonal_stripes"),
        (("bpm", "beat"), "music_bpm_pulse"),
        (("vu", "meter"), "music_vu_center"),
        (("equalizer", "eq", "spectrum"), "equalizer_bars"),
        (("bass", "ripple"), "music_bass_ripples"),
        (("psychedel",), "music_psychedelica"),
        (("vertigo",), "music_red_vertigo"),
        (("sparkl", "present", "night sky"), "fine_sparkles"),
        (("twinkle", "star"), "bright_twinkle"),
        (("sunset", "gradient", "peachy", "vintage"), "gradient_flow"),
        (("rainbow",), "rainbow_wave"),
    )
    for keywords, preset in mapping:
        if any(kw in blob for kw in keywords):
            return preset
    return "rainbow_wave"


def _guess_render_style(preset: str, preview_url: str, item: dict[str, Any]) -> str:
    """Choose best adaptive render style matching Twinkly's mobile app."""
    if preset in (
        "pixel_heart",
        "pixel_arcade",
        "halloween_pumpkin",
        "snake",
        "candy_cane",
        "diagonal_stripes",
        "tartan",
        "checkered_flag",
        "christmas_tree",
        "matrix_rain",
        "neon_grid",
        "equalizer_bars",
    ):
        return "pixel_matrix"
    if preset in ("fine_sparkles", "snow", "bright_twinkle", "sparkle_twinkle", "shooting_star", "confetti_party"):
        return "fine_particles"
    raw_style = str(item.get("render_style") or "").lower()
    if raw_style in ("hd_shader", "pixel_matrix", "fine_particles"):
        return raw_style
    return "hd_shader"


@dataclass(slots=True)
class CloudAccountResult:
    """Result of cloud login and hybrid LAN + Cloud device/scene discovery."""

    authenticated: bool = False
    email: str = ""
    devices: list[DiscoveredTwinklyDevice] = field(default_factory=list)
    cloud_devices: list[DiscoveredTwinklyDevice] = field(default_factory=list)
    lan_only_devices: list[DiscoveredTwinklyDevice] = field(default_factory=list)
    scenes: list[str] = field(default_factory=list)
    compositions: dict[str, str] = field(default_factory=dict)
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


def _extract_id_list(raw: Any, limit: int = 3) -> list[str]:
    """Extract up to `limit` unique object/device/user IDs from a Cloud JSON payload."""
    found: list[str] = []
    items: list[dict[str, Any]] = []
    if isinstance(raw, list):
        items = [x for x in raw if isinstance(x, dict)]
    elif isinstance(raw, dict):
        for k in ("id", "uuid", "uid", "userId", "user_id"):
            v = raw.get(k)
            if v and str(v) not in found:
                found.append(str(v))
                if len(found) >= limit:
                    return found
        for k in ("data", "items", "objects", "devices", "results"):
            sub = raw.get(k)
            if isinstance(sub, list):
                items.extend([x for x in sub if isinstance(x, dict)])
    for item in items:
        for k in ("id", "uuid", "uid"):
            v = item.get(k)
            if v and str(v) not in found:
                found.append(str(v))
                break
        if len(found) >= limit:
            break
    return found


def _safe_url(val: Any) -> str:
    if isinstance(val, str):
        s = val.strip()
        if s.startswith(("http://", "https://")):
            return s
    return ""


def _walk_candidate_records(
    obj: Any,
    out_effects: list[dict[str, Any]],
    out_packs: list[dict[str, Any]],
    depth: int = 0,
) -> None:
    """Recursively locate effect/movie/animation/pack dicts inside arbitrary Cloud responses."""
    if depth > 4:
        return
    if isinstance(obj, list):
        for item in obj:
            _walk_candidate_records(item, out_effects, out_packs, depth + 1)
        return
    if not isinstance(obj, dict):
        return

    keys_l = {str(k).lower() for k in obj.keys()}
    has_id = bool(keys_l & {"id", "uuid", "uniqueid", "unique_id", "uid"})
    has_name = bool(keys_l & {"name", "title", "label"})
    looks_like_pack = bool(keys_l & {"effect_ids", "effectids", "effects", "movies"}) and has_id and has_name
    looks_like_effect = (
        has_id
        and has_name
        and bool(
            keys_l
            & {
                "previewurl", "preview_url", "videourl", "video_url",
                "gifurl", "gif_url", "thumbnail", "thumbnailurl", "thumbnail_url",
                "fps", "framesnumber", "frames_number", "duration", "shader",
                "descriptors", "descriptortype", "descriptor_type", "media",
                "asseturl", "asset_url", "animation", "packid", "pack_id",
            }
        )
    )
    if looks_like_pack and not looks_like_effect:
        out_packs.append(obj)
    elif looks_like_effect:
        out_effects.append(obj)

    for k, v in obj.items():
        if isinstance(v, (dict, list)):
            kl = str(k).lower()
            if kl in ("effects", "movies", "animations", "gallery", "items", "data", "results", "assets", "presets", "favorites", "library"):
                _walk_candidate_records(v, out_effects, out_packs, depth + 1)
            elif kl in ("packs", "bundles", "collections"):
                if isinstance(v, list):
                    for p in v:
                        if isinstance(p, dict):
                            out_packs.append(p)
                _walk_candidate_records(v, out_effects, out_packs, depth + 1)


class TwinklyCloudClient:
    """Client for Twinkly Cloud (/v1, /v2, /v3) & LAN discovery."""

    def __init__(self, session: aiohttp.ClientSession | None = None) -> None:
        self._session = session
        self._owns_session = session is None
        self._token: str | None = None

    @property
    def token(self) -> str | None:
        return self._token

    def set_token(self, token: str | None) -> None:
        self._token = token or None

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0)
            )
            self._owns_session = True
        return self._session

    async def close(self) -> None:
        if self._owns_session and self._session and not self._session.closed:
            await self._session.close()

    def _cloud_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": _CLOUD_USER_AGENT,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def login(self, email: str, password: str) -> bool:
        """Authenticate against Twinkly Cloud /v2/auth using username + password."""
        if not email or not password:
            return False
        session = await self._ensure_session()
        base = TWINKLY_CLOUD_BASE
        try:
            async with session.post(
                f"{base}/auth",
                json={"username": email, "password": password},
                headers={"Accept": "application/json", "User-Agent": _CLOUD_USER_AGENT},
                timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0),
            ) as resp:
                if resp.status in (200, 201):
                    data = await resp.json(content_type=None)
                    token = _extract_token(data)
                    if token:
                        self._token = token
                        return True
                else:
                    _LOGGER.debug("Twinkly Cloud /v2/auth returned HTTP %s", resp.status)
        except Exception as err:
            _LOGGER.debug("Twinkly cloud /v2/auth error: %s", err)
        return False

    async def fetch_cloud_inventory(self) -> dict[str, Any]:
        """Fetch /v2/devices, /v2/objects, and /v2/users/me concurrently."""
        if not self._token:
            return {}
        session = await self._ensure_session()
        headers = self._cloud_headers()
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
                            inventory[bucket].extend([x for x in data if isinstance(x, dict)])
                        elif isinstance(data, dict):
                            found_list = False
                            for k in dict.fromkeys((bucket, "data", "items", "devices", "objects")):
                                sub = data.get(k)
                                if isinstance(sub, list):
                                    inventory[bucket].extend([x for x in sub if isinstance(x, dict)])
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

    async def fetch_cloud_effects_catalog(
        self,
        *,
        verbose_log: bool = False,
    ) -> dict[str, Any]:
        """Deeply probe Twinkly Cloud (/v1, /v2, /v3 + dynamic user/object/device sub-routes)."""
        synced_at = datetime.now(timezone.utc).isoformat()
        if not self._token:
            return {
                "authenticated": False,
                "cloud_effects": [],
                "cloud_packs": [],
                "cloud_scenes": [],
                "synced_at": synced_at,
                "diagnostics": {
                    "endpoints_probed": {},
                    "ok_endpoints": {},
                    "found_effects": 0,
                    "found_packs": 0,
                    "found_scenes": 0,
                },
            }

        session = await self._ensure_session()
        headers = self._cloud_headers()
        origin = TWINKLY_CLOUD_BASE[:-3] if TWINKLY_CLOUD_BASE.endswith("/v2") else TWINKLY_CLOUD_ORIGIN
        sem = asyncio.Semaphore(8)

        probed_status: dict[str, int] = {}
        ok_endpoints: dict[str, dict[str, Any]] = {}
        payloads: dict[str, Any] = {}

        async def _probe_path(full_path: str) -> None:
            async with sem:
                url = f"{origin}{full_path}"
                try:
                    async with session.get(
                        url,
                        headers=headers,
                        timeout=aiohttp.ClientTimeout(total=8.0, connect=4.0, sock_read=6.0),
                    ) as resp:
                        probed_status[full_path] = resp.status
                        if resp.status == 200:
                            try:
                                data = await resp.json(content_type=None)
                            except Exception:
                                return
                            payloads[full_path] = data
                            if isinstance(data, list):
                                sample = data[0] if data and isinstance(data[0], dict) else {}
                                ok_endpoints[full_path] = {
                                    "count": len(data),
                                    "top_keys": ["<list>"],
                                    "sample_keys": sorted(str(k) for k in sample.keys())[:20],
                                    "sample_name": str(sample.get("name") or sample.get("title") or "")[:40],
                                }
                            elif isinstance(data, dict):
                                sample = {}
                                count = 1
                                for k in ("effects", "movies", "packs", "scenes", "items", "data", "objects", "devices"):
                                    sub = data.get(k)
                                    if isinstance(sub, list):
                                        count = len(sub)
                                        if sub and isinstance(sub[0], dict):
                                            sample = sub[0]
                                        break
                                ok_endpoints[full_path] = {
                                    "count": count,
                                    "top_keys": sorted(str(k) for k in data.keys())[:20],
                                    "sample_keys": sorted(str(k) for k in sample.keys())[:20],
                                    "sample_name": str(sample.get("name") or sample.get("title") or "")[:40],
                                }
                except Exception:
                    probed_status[full_path] = 0

        # Phase 1: bootstrap identity/object/device IDs
        await asyncio.gather(
            _probe_path("/v2/users/me"),
            _probe_path("/v2/objects"),
            _probe_path("/v2/devices"),
        )
        user_ids = _extract_id_list(payloads.get("/v2/users/me"), limit=1)
        object_ids = _extract_id_list(payloads.get("/v2/objects"), limit=3)
        device_ids = _extract_id_list(payloads.get("/v2/devices"), limit=3)

        # Phase 2: broad catalog probe across /v2, /v1, /v3 + dynamic resource sub-routes
        candidates: list[str] = [
            "/v2/effects",
            "/v2/effects/packs",
            "/v2/effects/gallery",
            "/v2/effects/catalog",
            "/v2/effects/explore",
            "/v2/effects/public",
            "/v2/effects/store",
            "/v2/effects/tags",
            "/v2/effects/categories",
            "/v2/packs",
            "/v2/gallery",
            "/v2/explore",
            "/v2/discover",
            "/v2/catalog",
            "/v2/animations",
            "/v2/movies",
            "/v2/playlists",
            "/v2/assets",
            "/v2/media",
            "/v2/collections",
            "/v2/bundles",
            "/v2/presets",
            "/v2/scenes",
            "/v2/installations",
            "/v2/fx",
            "/v2/library",
            "/v2/users/me/effects",
            "/v2/users/me/movies",
            "/v2/users/me/gallery",
            "/v2/users/me/favorites",
            "/v2/users/me/playlists",
            "/v2/users/me/scenes",
            "/v2/users/me/objects",
            "/v1/effects",
            "/v1/movies",
            "/v1/packs",
            "/v1/gallery",
            "/v3/effects",
            "/v3/packs",
            "/v3/gallery",
            "/v3/explore",
        ]
        for uid in user_ids:
            candidates.extend([f"/v2/users/{uid}/effects", f"/v2/users/{uid}/movies"])
        for oid in object_ids:
            candidates.extend(
                [
                    f"/v2/objects/{oid}/effects",
                    f"/v2/objects/{oid}/movies",
                    f"/v2/objects/{oid}/playlists",
                ]
            )
        for did in device_ids:
            candidates.append(f"/v2/devices/{did}/movies")

        await asyncio.gather(*(_probe_path(p) for p in dict.fromkeys(candidates)))

        # Phase 3: normalize discovered effects, packs, and scenes
        raw_effects: list[dict[str, Any]] = []
        raw_packs: list[dict[str, Any]] = []
        for path, body in payloads.items():
            if path in ("/v2/users/me", "/v2/devices"):
                continue
            if path == "/v2/objects":
                _walk_candidate_records(body, raw_effects, raw_packs, depth=0)
                continue
            if any(k in path for k in ("/effects", "/movies", "/animations", "/gallery", "/explore", "/discover", "/catalog", "/assets", "/media", "/fx", "/library", "/favorites", "/presets")):
                if isinstance(body, list):
                    raw_effects.extend([x for x in body if isinstance(x, dict)])
                elif isinstance(body, dict):
                    for key in ("effects", "movies", "animations", "items", "data", "results", "assets", "presets"):
                        sub = body.get(key)
                        if isinstance(sub, list):
                            raw_effects.extend([x for x in sub if isinstance(x, dict)])
                            break
            if any(k in path for k in ("/packs", "/bundles", "/collections")):
                if isinstance(body, list):
                    raw_packs.extend([x for x in body if isinstance(x, dict)])
                elif isinstance(body, dict):
                    for key in ("packs", "bundles", "collections", "items", "data", "results"):
                        sub = body.get(key)
                        if isinstance(sub, list):
                            raw_packs.extend([x for x in sub if isinstance(x, dict)])
                            break
            _walk_candidate_records(body, raw_effects, raw_packs, depth=0)

        cloud_effects: list[dict[str, Any]] = []
        seen_eff_ids: set[str] = set()
        for item in raw_effects:
            raw_id = str(
                item.get("id")
                or item.get("uuid")
                or item.get("unique_id")
                or item.get("uniqueId")
                or item.get("uid")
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
            preview_url = (
                _safe_url(item.get("preview_url"))
                or _safe_url(item.get("previewUrl"))
                or _safe_url(item.get("gif_url"))
                or _safe_url(item.get("gifUrl"))
                or _safe_url(item.get("thumbnail_url"))
                or _safe_url(item.get("thumbnailUrl"))
                or _safe_url(item.get("thumbnail"))
                or _safe_url(item.get("image"))
                or _safe_url(item.get("icon"))
            )
            video_url = (
                _safe_url(item.get("video_url"))
                or _safe_url(item.get("videoUrl"))
                or _safe_url(item.get("mp4_url"))
                or _safe_url(item.get("mp4Url"))
            )
            if not video_url and preview_url.lower().endswith((".mp4", ".webm")):
                video_url = preview_url
            created = str(
                item.get("created") or item.get("created_at") or item.get("createdAt") or item.get("updated") or synced_at
            )[:10]
            pack_id = item.get("pack_id") or item.get("packId")
            preset = _guess_preset_for_cloud_effect(name, tags)
            rstyle = _guess_render_style(preset, preview_url, item)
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
                    "render_style": rstyle,
                    "preview_res": 160 if rstyle == "fine_particles" else (24 if rstyle == "pixel_matrix" else 96),
                    "preview_url": preview_url,
                    "video_url": video_url,
                    "fps": int(item.get("fps") or 24),
                    "duration": float(item.get("duration") or 6.0),
                    "params": {
                        "speed": 1.0,
                        "scale": 1.0,
                        "primary_color": "#ff007f",
                        "secondary_color": "#00e5ff",
                        "tertiary_color": "#7c00ff",
                    },
                    "description": str(item.get("description") or "Эффект синхронизирован из облака Twinkly"),
                }
            )

        cloud_packs: list[dict[str, Any]] = []
        seen_pack_ids: set[str] = set()
        for item in raw_packs:
            raw_pid = str(item.get("id") or item.get("uuid") or "").strip()
            if not raw_pid:
                continue
            pid = f"cloud_pack_{raw_pid}"
            if pid in seen_pack_ids:
                continue
            seen_pack_ids.add(pid)
            raw_eids = item.get("effect_ids") or item.get("effectIds") or item.get("effects") or []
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
        for spath in ("/v2/scenes", "/v2/users/me/scenes"):
            sbody = payloads.get(spath)
            slist = sbody if isinstance(sbody, list) else (sbody.get("scenes") or sbody.get("data") or [] if isinstance(sbody, dict) else [])
            if isinstance(slist, list):
                for item in slist:
                    if isinstance(item, dict):
                        sname = str(item.get("name") or item.get("title") or "").strip()
                        if sname:
                            cloud_scenes.append(
                                {"id": str(item.get("id") or item.get("uuid") or sname), "name": sname, "source": "cloud"}
                            )

        non_zero = [s for s in probed_status.values() if s > 0]
        auth_ok = bool(not non_zero or any(s not in (401, 403) for s in non_zero))

        diagnostics: dict[str, Any] = {
            "endpoints_probed": probed_status,
            "ok_endpoints": ok_endpoints,
            "found_effects": len(cloud_effects),
            "found_packs": len(cloud_packs),
            "found_scenes": len(cloud_scenes),
        }
        if verbose_log:
            _LOGGER.warning(
                "Twinkly Cloud catalog discovery: auth_ok=%s ok_endpoints=%s effects=%d packs=%d scenes=%d",
                auth_ok,
                list(ok_endpoints.keys()),
                len(cloud_effects),
                len(cloud_packs),
                len(cloud_scenes),
            )

        return {
            "authenticated": auth_ok,
            "cloud_effects": cloud_effects,
            "cloud_packs": cloud_packs,
            "cloud_scenes": cloud_scenes,
            "synced_at": synced_at,
            "diagnostics": diagnostics,
        }

    async def _async_cloud_flow(
        self, email: str, password: str
    ) -> tuple[bool, dict[str, Any]]:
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
                obj.get("scene") or obj.get("room") or obj.get("environment") or obj.get("location") or ""
            )
            if scene:
                scenes_set.add(scene)

            sub_devs = obj.get("devices") or obj.get("controllers") or obj.get("members") or obj.get("items") or []
            if isinstance(sub_devs, list) and len(sub_devs) > 1 and obj_name:
                gid = obj_id or obj_name
                compositions[gid] = obj_name
                for sd in sub_devs:
                    if isinstance(sd, dict):
                        smac = _normalize_mac(str(sd.get("mac") or sd.get("hw_address") or ""))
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
            if cdev.get("deleted") or cdev.get("is_deleted") or cdev.get("archived") or cdev.get("disabled") is True:
                continue
            mac = _normalize_mac(str(cdev.get("mac") or cdev.get("hw_address") or cdev.get("mac_address") or ""))
            uid = str(cdev.get("uniqueId") or cdev.get("uuid") or cdev.get("id") or cdev.get("uid") or "")
            key = mac or uid.lower()
            if not key or key in seen_keys:
                continue

            pcode = str(
                cdev.get("productCode") or cdev.get("product_code") or cdev.get("model") or cdev.get("type") or cdev.get("device_type") or ""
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

            name = str(cdev.get("name") or cdev.get("device_name") or ("Twinkly Music" if is_music else "Twinkly"))
            dev_updated = str(cdev.get("updated") or "")
            obj_created = obj_created_by_name.get(name, "")
            if not is_music and dev_updated and obj_created and dev_updated[:10] < obj_created[:10]:
                continue

            seen_keys.add(key)
            leds = int(cdev.get("ledCount") or cdev.get("number_of_led") or cdev.get("led_count") or cdev.get("leds") or 0)
            profile = "MUSIC" if is_music else str(cdev.get("ledProfile") or cdev.get("led_profile") or "RGB").upper()
            fw_ver = str(cdev.get("firmware") or cdev.get("fw_version") or "")
            host_ip = str(cdev.get("ip") or cdev.get("local_ip") or cdev.get("ip_address") or cdev.get("host") or "")
            scene = str(cdev.get("scene") or cdev.get("room") or cdev.get("installation_name") or "")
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
                    host=host_ip, name=name, mac=mac, uuid=uid, product_code=pcode,
                    number_of_led=leds, led_profile=profile, fw_version=fw_ver,
                    sync_mode=sync_mode, group_uid=group_uid, scene_name=scene,
                    composition_name=comp_name, source="cloud", online=bool(is_music and host_ip),
                )
            )
        return cloud_devices, compositions, scenes_set

    async def async_discover_account_and_lan(
        self,
        email: str = "",
        password: str = "",
        extra_hosts: list[str] | None = None,
    ) -> CloudAccountResult:
        session = await self._ensure_session()
        (cloud_ok, cloud_inv), lan_devices = await asyncio.gather(
            self._async_cloud_flow(email, password),
            async_discover_twinkly_devices(session=session, extra_hosts=extra_hosts, timeout=1.4),
        )
        cloud_devices, compositions, scenes_set = self._parse_cloud_records(cloud_inv)

        lan_by_mac = {_normalize_mac(ld.mac): ld for ld in lan_devices if ld.mac}
        lan_by_uuid = {ld.uuid.lower(): ld for ld in lan_devices if ld.uuid}

        final_cloud_devices: list[DiscoveredTwinklyDevice] = []
        matched_lan_ids: set[str] = set()
        for cdev in cloud_devices:
            matched_lan = (lan_by_mac.get(_normalize_mac(cdev.mac)) if cdev.mac else None) or (
                lan_by_uuid.get(cdev.uuid.lower()) if cdev.uuid else None
            )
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
                    probed = await async_probe_discovered_host(cdev.host, session=session, fallback_name=cdev.name)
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

        lan_only_devices = [ld for ld in lan_devices if ld.unique_id not in matched_lan_ids]
        merged_devices = final_cloud_devices + lan_only_devices

        master_names = {d.group_uid: d.name for d in merged_devices if d.sync_mode == "master" and d.group_uid}
        for dev in merged_devices:
            if dev.group_uid:
                comp_name = compositions.get(dev.group_uid, master_names.get(dev.group_uid, f"Группа {dev.group_uid[:6]}"))
                dev.composition_name = comp_name
                compositions[dev.group_uid] = comp_name

        return CloudAccountResult(
            authenticated=cloud_ok, email=email, devices=merged_devices,
            cloud_devices=final_cloud_devices, lan_only_devices=lan_only_devices,
            scenes=sorted(scenes_set), compositions=compositions,
        )

    async def get_gallery_catalog(self) -> list[dict[str, Any]]:
        return list(CURATED_GALLERY_TEMPLATES)

    async def get_effect_packs(self) -> list[dict[str, Any]]:
        return list(CURATED_EFFECT_PACKS)
