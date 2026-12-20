"""Twinkly Cloud account sync, deep catalog discovery, effect packs, and 80+ gallery catalog."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import gzip
import json
import logging
import struct
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp

from .discovery import (
    DiscoveredTwinklyDevice,
    async_discover_twinkly_devices,
    async_probe_discovered_host,
)
from .models import LedCoordinate

_LOGGER = logging.getLogger(__name__)


class TwinklyCloudAuthError(RuntimeError):
    """Raised when Twinkly Cloud rejects the Bearer token (HTTP 401/403)."""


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
    {"id": "WLED/LedFx", "label": "WLED / LedFx", "icon": "🎛"},
    {"id": "Mapped 2D", "label": "Mapped 2D", "icon": "🗺"},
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
    # 8 New Music / Audio-Reactive templates (WLED SR & LedFx inspired)
    _tpl(
        "gallery_music_gravcentric", "Gravcentric VU", "Music", "music_gravcentric",
        ["Music", "WLED/LedFx", "Celebration"], "2025-02-01",
        "WLED Sound Reactive: гравитационный VU-метр из центра с падающими пиками",
        "#ff007f", "#00f0ff", "#7c3aed",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_energy_burst", "Energy Burst", "Music", "music_energy_burst",
        ["Music", "WLED/LedFx", "Gaming"], "2025-02-02",
        "LedFx Energy: симметричные басовые, средние и высокие импульсы из центра",
        "#ef4444", "#22d3ee", "#a855f7",
        fps=30, duration=5.0, speed=1.3, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_scroll_flow", "Scroll Flow", "Music", "music_scroll_flow",
        ["Music", "WLED/LedFx", "Art"], "2025-02-03",
        "LedFx Scroll: бегущие наружу цветовые волны в такт басу",
        "#f43f5e", "#06b6d4", "#3b0764",
        fps=28, duration=5.0, speed=1.25, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_wavelength", "Wavelength", "Music", "music_wavelength",
        ["Music", "WLED/LedFx", "Mapped 2D"], "2025-02-04",
        "LedFx Wavelength: гармоническая волна, объединяющая бас, середину и верх",
        "#22d3ee", "#a855f7", "#0f172a",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_pitch_spectrum", "Pitch Spectrum", "Music", "music_pitch_spectrum",
        ["Music", "WLED/LedFx", "Mapped 2D"], "2025-02-05",
        "LedFx Pitch Spectrum: многополосный анализатор спектра по ширине и высоте",
        "#10b981", "#f59e0b", "#6366f1",
        fps=28, duration=5.0, speed=1.2, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_bpm_strobe", "BPM Strobe", "Music", "music_bpm_strobe",
        ["Music", "WLED/LedFx", "Celebration"], "2025-02-06",
        "LedFx BPM Strobe: ритмичные стробоскопические вспышки на дропах",
        "#ec4899", "#38bdf8", "#090d24",
        fps=30, duration=4.0, speed=1.35, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_audio_halo", "Radial Audio Halo", "Music", "music_audio_halo",
        ["Music", "WLED/LedFx", "Mapped 2D"], "2025-02-07",
        "Круговой 360° анализатор спектра вокруг пульсирующего басового ядра",
        "#f97316", "#22d3ee", "#1e1b4b",
        fps=30, duration=5.0, speed=1.25, pack_id="pack_music",
    ),
    _tpl(
        "gallery_music_waterfall_geq", "2D GEQ Waterfall", "Music", "music_waterfall_geq",
        ["Music", "WLED/LedFx", "Mapped 2D", "Pixelart"], "2025-02-08",
        "WLED 2D GEQ: 12-полосный эквалайзер с водопадом истории и белыми пиками",
        "#22c55e", "#facc15", "#ec4899",
        fps=26, duration=5.0, speed=1.2, pack_id="pack_music", render_style="pixel_matrix", preview_res=24,
    ),
    # 8 New 2D Mapped templates (WLED 2D, Pixelblaze 2D, FastLED)
    _tpl(
        "gallery_mapped_lissajous", "Lissajous Curves", "Art", "mapped_lissajous",
        ["Mapped 2D", "WLED/LedFx", "Art"], "2025-02-09",
        "WLED 2D Lissajous: параметрические фигуры Лиссажу со светящимся следом",
        "#00f0ff", "#ff007f", "#1e1b4b",
        fps=26, duration=6.0, speed=1.0, pack_id="pack_mapped_2d",
    ),
    _tpl(
        "gallery_mapped_dna_spiral", "DNA Double Spiral", "Art", "mapped_dna_spiral",
        ["Mapped 2D", "WLED/LedFx", "Gaming"], "2025-02-10",
        "WLED 2D DNA: двойная вращающаяся спираль ДНК с перемычками",
        "#06b6d4", "#ec4899", "#facc15",
        fps=26, duration=6.0, speed=1.0, pack_id="pack_mapped_2d",
    ),
    _tpl(
        "gallery_mapped_metaballs_2d", "Liquid Metaballs", "Art", "mapped_metaballs_2d",
        ["Mapped 2D", "WLED/LedFx", "Ambience"], "2025-02-11",
        "Pixelblaze 2D SDF: органически сливающиеся жидкие неоновые сферы",
        "#a855f7", "#22d3ee", "#ec4899",
        fps=24, duration=7.0, speed=0.95, pack_id="pack_mapped_2d",
    ),
    _tpl(
        "gallery_mapped_raindrops_2d", "Raindrops & Ripples", "Ambience", "mapped_raindrops_2d",
        ["Mapped 2D", "WLED/LedFx", "Ambience"], "2025-02-12",
        "WLED 2D Ripples: интерферирующие круги на воде от падающих капель",
        "#e0f2fe", "#38bdf8", "#082f49",
        fps=24, duration=6.0, speed=0.95, pack_id="pack_mapped_2d",
    ),
    _tpl(
        "gallery_mapped_sun_radiation", "Sun Radiation", "Art", "mapped_sun_radiation",
        ["Mapped 2D", "WLED/LedFx", "Celebration"], "2025-02-13",
        "WLED 2D Sun Radiation: солнечная корона и вращающиеся лучи плазмы",
        "#ef4444", "#f59e0b", "#fef08a",
        fps=24, duration=6.0, speed=1.0, pack_id="pack_mapped_2d",
    ),
    _tpl(
        "gallery_mapped_julia_fractal", "Julia Fractal Flow", "Art", "mapped_julia_fractal",
        ["Mapped 2D", "WLED/LedFx", "Gaming"], "2025-02-14",
        "Живой анимационный фрактал Жюлиа для плоских штор и матриц",
        "#7c3aed", "#06b6d4", "#1e1b4b",
        fps=22, duration=8.0, speed=0.85, pack_id="pack_mapped_2d",
    ),
    _tpl(
        "gallery_mapped_bouncing_balls", "Gravity Bouncing Balls", "Pixelart", "mapped_bouncing_balls",
        ["Mapped 2D", "WLED/LedFx", "Pixelart"], "2025-02-15",
        "FastLED: прыгающие светящиеся шары с физикой гравитации",
        "#ff007f", "#00f0ff", "#facc15",
        fps=26, duration=6.0, speed=1.1, pack_id="pack_mapped_2d", render_style="pixel_matrix", preview_res=24,
    ),
    _tpl(
        "gallery_mapped_twinklefox", "TwinkleFOX Pride", "Ambience", "mapped_twinklefox",
        ["Mapped 2D", "WLED/LedFx", "Christmas"], "2025-02-16",
        "FastLED TwinkleFOX: бархатистое синусоидальное мерцание каждого диода",
        "#ff5e3a", "#38bdf8", "#a855f7",
        fps=24, duration=8.0, speed=0.9, pack_id="pack_mapped_2d",
    ),
    # 8 New True 3D Volumetric templates (standupmaths/xmastree, Pixelblaze 3D SDF)
    _tpl(
        "gallery_vol3d_rotating_plane", "3D Rotating Plane", "3D", "vol3d_rotating_plane",
        ["3D", "WLED/LedFx", "Art"], "2025-02-17",
        "XmasTree 3D: светящаяся плоскость, рассекающая ёлку по X/Y/Z",
        "#ff007f", "#00e5ff", "#ffffff",
        fps=26, duration=7.0, speed=1.0, compatibility=["tree", "string", "all"], pack_id="pack_volumetric_3d",
    ),
    _tpl(
        "gallery_vol3d_expanding_spheres", "3D Expanding Spheres", "3D", "vol3d_expanding_spheres",
        ["3D", "WLED/LedFx", "Ambience"], "2025-02-18",
        "3D SDF: объёмные сферические волны, расходящиеся из центра ёлки",
        "#06b6d4", "#ec4899", "#7c3aed",
        fps=24, duration=6.0, speed=1.0, compatibility=["tree", "string", "all"], pack_id="pack_volumetric_3d",
    ),
    _tpl(
        "gallery_vol3d_barber_pole", "3D Barber Pole", "3D", "vol3d_barber_pole",
        ["3D", "Christmas", "Celebration"], "2025-02-19",
        "Цилиндрическая 3D-спираль вокруг оси Y с реальной глубиной Z",
        "#ef4444", "#0284c7", "#ffffff",
        fps=24, duration=6.0, speed=1.0, compatibility=["tree", "string", "all"], pack_id="pack_volumetric_3d",
    ),
    _tpl(
        "gallery_vol3d_beacon_lighthouse", "3D Lighthouse Beacon", "3D", "vol3d_beacon_lighthouse",
        ["3D", "Art", "Celebration"], "2025-02-20",
        "Два объёмных луча маяка, вращающихся на 360° вокруг ёлки",
        "#facc15", "#38bdf8", "#0f172a",
        fps=28, duration=6.0, speed=1.05, compatibility=["tree", "string", "all"], pack_id="pack_volumetric_3d",
    ),
    _tpl(
        "gallery_vol3d_gyro_rings", "3D Gyroscope Rings", "3D", "vol3d_gyro_rings",
        ["3D", "WLED/LedFx", "Gaming"], "2025-02-21",
        "Pixelblaze 3D: три взаимно перпендикулярных вращающихся кольца гироскопа",
        "#ff007f", "#00f0ff", "#facc15",
        fps=26, duration=7.0, speed=1.0, compatibility=["tree", "string", "all"], pack_id="pack_volumetric_3d",
    ),
    _tpl(
        "gallery_vol3d_cube_wireframe", "3D Cube & Octants", "3D", "vol3d_cube_wireframe",
        ["3D", "WLED/LedFx", "Gaming"], "2025-02-22",
        "Вращающийся 3D-каркас и 8 цветных октантов в объёме гирлянды",
        "#ec4899", "#06b6d4", "#ffffff",
        fps=24, duration=7.0, speed=0.95, compatibility=["tree", "string", "all"], pack_id="pack_volumetric_3d",
    ),
    _tpl(
        "gallery_vol3d_volumetric_fireworks", "3D Volumetric Fireworks", "3D", "vol3d_volumetric_fireworks",
        ["3D", "Celebration", "Christmas"], "2025-02-23",
        "Настоящие 3D-взрывы фейерверков в координатах (X, Y, Z) с осыпанием",
        "#facc15", "#ec4899", "#06b6d4",
        fps=28, duration=6.0, speed=1.0, compatibility=["tree", "string", "all"], pack_id="pack_volumetric_3d",
    ),
    _tpl(
        "gallery_vol3d_starfield_warp", "3D Starfield Warp", "3D", "vol3d_starfield_warp",
        ["3D", "Gaming", "Ambience"], "2025-02-24",
        "Гиперпрыжок сквозь объёмное звёздное поле по оси глубины Z",
        "#a855f7", "#38bdf8", "#090d24",
        fps=28, duration=6.0, speed=1.15, compatibility=["tree", "string", "all"], pack_id="pack_volumetric_3d",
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
        "name": "Club & Music Pro",
        "category": "Music",
        "description": "16 светомузыкальных пресетов (WLED Sound Reactive, LedFx, xled_plus)",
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
            "gallery_music_gravcentric",
            "gallery_music_energy_burst",
            "gallery_music_scroll_flow",
            "gallery_music_wavelength",
            "gallery_music_pitch_spectrum",
            "gallery_music_bpm_strobe",
            "gallery_music_audio_halo",
            "gallery_music_waterfall_geq",
        ],
    },
    {
        "id": "pack_mapped_2d",
        "name": "2D Mapped Studio",
        "category": "Mapped 2D",
        "description": "WLED 2D, Pixelblaze и FastLED: Лиссажу, ДНК, метаболлы, фрактал Жюлиа, TwinkleFOX",
        "accent_gradient": "linear-gradient(135deg, #172554 0%, #0284c7 50%, #a855f7 100%)",
        "effect_ids": [
            "gallery_mapped_lissajous",
            "gallery_mapped_dna_spiral",
            "gallery_mapped_metaballs_2d",
            "gallery_mapped_raindrops_2d",
            "gallery_mapped_sun_radiation",
            "gallery_mapped_julia_fractal",
            "gallery_mapped_bouncing_balls",
            "gallery_mapped_twinklefox",
            "gallery_neon_grid",
            "gallery_ocean_caustics",
        ],
    },
    {
        "id": "pack_volumetric_3d",
        "name": "3D Volumetric Tree",
        "category": "3D",
        "description": "XmasTree & Pixelblaze 3D SDF: плоскость, сферы, маяк, гироскоп, куб и 3D-салют",
        "accent_gradient": "linear-gradient(135deg, #3b0764 0%, #6366f1 50%, #06b6d4 100%)",
        "effect_ids": [
            "gallery_vol3d_rotating_plane",
            "gallery_vol3d_expanding_spheres",
            "gallery_vol3d_barber_pole",
            "gallery_vol3d_beacon_lighthouse",
            "gallery_vol3d_gyro_rings",
            "gallery_vol3d_cube_wireframe",
            "gallery_vol3d_volumetric_fireworks",
            "gallery_vol3d_starfield_warp",
            "gallery_helix_3d",
            "gallery_vortex_3d",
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
        (("lissajous",), "mapped_lissajous"),
        (("dna", "helix"), "mapped_dna_spiral"),
        (("metaball", "lava", "blob"), "mapped_metaballs_2d"),
        (("ripple", "raindrop", "droplet"), "mapped_raindrops_2d"),
        (("sun", "solar", "radiat"), "mapped_sun_radiation"),
        (("fractal", "julia", "mandel"), "mapped_julia_fractal"),
        (("bounce", "ball"), "mapped_bouncing_balls"),
        (("twinklefox",), "mapped_twinklefox"),
        (("sphere", "orb"), "vol3d_expanding_spheres"),
        (("cube", "octant"), "vol3d_cube_wireframe"),
        (("beacon", "lighthouse"), "vol3d_beacon_lighthouse"),
        (("gyro", "gimbal"), "vol3d_gyro_rings"),
        (("warp", "starfield", "hyper"), "vol3d_starfield_warp"),
        (("strobe",), "music_bpm_strobe"),
        (("waterfall", "geq"), "music_waterfall_geq"),
        (("gravcentric",), "music_gravcentric"),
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


def _extract_refresh_token(data: Any) -> str | None:
    """Extract refresh token from Twinkly Cloud /v2/auth or /v2/auth/refresh response."""
    if not isinstance(data, dict):
        return None
    for key in ("refreshToken", "refresh_token"):
        val = data.get(key)
        if isinstance(val, str) and val:
            return val
    for nested_key in ("data", "result", "auth", "session"):
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            rt = _extract_refresh_token(nested)
            if rt:
                return rt
    return None


_ALLOWED_PREVIEW_EXTS: tuple[str, ...] = (
    ".gif",
    ".webp",
    ".png",
    ".jpg",
    ".jpeg",
    ".mp4",
    ".webm",
)
_PREVIEW_CONTENT_TYPE_EXT: dict[str, str] = {
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}
_CLOUD_FIT_MODE_MAP: dict[str, str] = {
    "cover": "CROP",
    "contain": "FIT",
    "stretch": "STRETCH",
}
_COMPILED_HEADER_BYTES = 46


def _safe_url(val: Any) -> str:
    if isinstance(val, str):
        s = val.strip()
        if s.startswith(("http://", "https://")):
            return s
    return ""


def _url_ext(url: str) -> str:
    if not url:
        return ""
    path = urlsplit(url).path.lower()
    for ext in _ALLOWED_PREVIEW_EXTS:
        if path.endswith(ext):
            return ext
    return ""


def _is_video_url(url: str) -> bool:
    return _url_ext(url) in (".mp4", ".webm")


def _sniff_media_ext(data: bytes) -> str:
    """Detect image/video extension from magic bytes when Content-Type or URL lacks extension."""
    if len(data) < 12:
        return ""
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[4:8] == b"ftyp":
        return ".mp4"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return ".webm"
    return ""


def _find_ci_key(d: dict[str, Any], target: str) -> Any:
    """Case-insensitive dict lookup returning the value or None."""
    if target in d:
        return d[target]
    tl = target.lower()
    for k, v in d.items():
        if isinstance(k, str) and k.lower() == tl:
            return v
    return None


_NON_RGB_PROFILE_KEYS: frozenset[str] = frozenset(
    {"aww", "w", "mono", "white", "warmwhite", "warm_white"}
)
_PREVIEW_VIDEO_KEYS: tuple[str, ...] = (
    "mp4",
    "webm",
    "video",
    "hd",
    "animated",
)
_PREVIEW_LEAF_KEYS: tuple[str, ...] = (
    "mp4",
    "webm",
    "video",
    "hd",
    "animated",
    "webp",
    "gif",
    "url",
    "src",
    "uri",
    "default",
    "static",
)


def _summarize_previews_shape(node: Any, depth: int = 0) -> Any:
    """Return a safe structural summary of `previews` (key names -> extensions, never raw URLs)."""
    if isinstance(node, str):
        s = node.strip()
        if not s:
            return ""
        return _url_ext(s) or "<noext>"
    if isinstance(node, dict) and depth < 4:
        out: dict[str, Any] = {}
        for idx, (k, v) in enumerate(node.items()):
            if idx >= 12:
                break
            out[str(k)] = _summarize_previews_shape(v, depth + 1)
        return out
    if isinstance(node, list):
        return f"<list:{len(node)}>"
    return ""


def _extract_all_preview_candidates(item: dict[str, Any]) -> tuple[str, str, str, list[str]]:
    """Extract (preview_url, video_url, source_profile, all_candidates).

    Prioritizes full-color 2D/3D RGB/RGBW HD video (.mp4/.webm) over .webp/.gif and static
    images, skips AWW/W/MONO during primary collection, recursively inspects nested
    `previews["default"]` dicts, and appends `contentUrl` / `content.url` as a backup
    candidate (even extensionless for MEDIA effects so magic-byte sniffing can detect media).
    """
    candidates_video: list[str] = []
    candidates_image: list[str] = []
    backup_content_urls: list[str] = []
    used_aww = False

    def _collect(url_raw: Any, prefer_video: bool = False, prefer_animated: bool = False) -> None:
        u = _safe_url(url_raw)
        if not u:
            return
        ext = _url_ext(u)
        if prefer_video or _is_video_url(u):
            if ext in (".gif", ".webp", ".png", ".jpg", ".jpeg") and not prefer_video:
                pass
            elif _is_video_url(u) or (prefer_video and ext == ""):
                if u in candidates_video:
                    if prefer_video or prefer_animated:
                        candidates_video.remove(u)
                        candidates_video.insert(0, u)
                elif prefer_video and ext in (".mp4", ".webm"):
                    insert_pos = 0
                    while insert_pos < len(candidates_video) and _url_ext(candidates_video[insert_pos]) in (".mp4", ".webm"):
                        insert_pos += 1
                    candidates_video.insert(insert_pos, u)
                else:
                    candidates_video.append(u)
                return
        is_anim_img = prefer_animated or ext in (".gif", ".webp")
        if u in candidates_image:
            if is_anim_img and _url_ext(candidates_image[0]) not in (".gif", ".webp"):
                candidates_image.remove(u)
                candidates_image.insert(0, u)
            return
        if is_anim_img:
            insert_pos = 0
            while insert_pos < len(candidates_image) and _url_ext(candidates_image[insert_pos]) in (".gif", ".webp"):
                insert_pos += 1
            candidates_image.insert(insert_pos, u)
        else:
            candidates_image.append(u)

    def _collect_from_leaf(node: Any) -> None:
        """Collect URLs from a string or leaf dict (never descends into non-RGB profiles)."""
        if isinstance(node, str):
            _collect(node)
        elif isinstance(node, dict):
            for pref_key in _PREVIEW_LEAF_KEYS:
                val = _find_ci_key(node, pref_key)
                if isinstance(val, str):
                    _collect(
                        val,
                        prefer_video=pref_key in _PREVIEW_VIDEO_KEYS and (_is_video_url(val) or _url_ext(val) == ""),
                        prefer_animated=pref_key in (*_PREVIEW_VIDEO_KEYS, "webp", "gif"),
                    )

    def _collect_nested_preview_urls(node: Any, depth: int = 0) -> None:
        """Recursively collect RGB/RGBW preview URLs from nested dicts like previews['default']."""
        if depth > 4 or node is None:
            return
        if isinstance(node, str):
            _collect(node)
            return
        if not isinstance(node, dict):
            return
        # First check explicit RGB/RGBW sub-objects (skip AWW/W/MONO)
        for profile_key in ("RGB", "RGBW"):
            prof_obj = _find_ci_key(node, profile_key)
            if prof_obj is not None:
                _collect_nested_preview_urls(prof_obj, depth + 1)
        # Then check layout keys
        for layout_key in ("2d", "3d", "linear"):
            layout_obj = _find_ci_key(node, layout_key)
            if layout_obj is not None:
                _collect_nested_preview_urls(layout_obj, depth + 1)
        # Then check media leaf keys directly
        for pref_key in _PREVIEW_LEAF_KEYS:
            val = _find_ci_key(node, pref_key)
            if isinstance(val, str):
                _collect(
                    val,
                    prefer_video=pref_key in _PREVIEW_VIDEO_KEYS and (_is_video_url(val) or _url_ext(val) == ""),
                    prefer_animated=pref_key in (*_PREVIEW_VIDEO_KEYS, "webp", "gif"),
                )
            elif isinstance(val, dict):
                _collect_nested_preview_urls(val, depth + 1)
        # Any other unknown non-AWW child dicts/strings
        handled_keys = {
            "rgb", "rgbw", "2d", "3d", "linear", *_PREVIEW_LEAF_KEYS, *_NON_RGB_PROFILE_KEYS
        }
        for k, v in node.items():
            if isinstance(k, str) and k.lower() in handled_keys:
                continue
            if isinstance(v, (str, dict)):
                _collect_nested_preview_urls(v, depth + 1)

    previews_obj = item.get("previews")
    if isinstance(previews_obj, str):
        _collect(previews_obj)
    elif isinstance(previews_obj, dict):
        # 1. previews["2d"]["RGB"], ["RGBW"], direct non-profile leaf keys
        # 2. previews["3d"]["RGB"], ["RGBW"], direct non-profile leaf keys
        for layout_key in ("2d", "3d"):
            layout_obj = _find_ci_key(previews_obj, layout_key)
            if isinstance(layout_obj, str):
                _collect(layout_obj)
            elif isinstance(layout_obj, dict):
                for profile_key in ("RGB", "RGBW"):
                    prof_obj = _find_ci_key(layout_obj, profile_key)
                    if prof_obj is not None:
                        _collect_from_leaf(prof_obj)
                _collect_from_leaf(layout_obj)

        # 3. previews["default"] — recursively descend (supports nested RGB/2d/video dicts)
        default_val = _find_ci_key(previews_obj, "default")
        if default_val is not None:
            _collect_nested_preview_urls(default_val)

        # 4. previews["linear"]["RGB"], ["RGBW"]
        linear_obj = _find_ci_key(previews_obj, "linear")
        if isinstance(linear_obj, str):
            _collect(linear_obj)
        elif isinstance(linear_obj, dict):
            for profile_key in ("RGB", "RGBW"):
                prof_obj = _find_ci_key(linear_obj, profile_key)
                if prof_obj is not None:
                    _collect_from_leaf(prof_obj)
            _collect_from_leaf(linear_obj)

        # 5. Top-level RGB/RGBW and direct media keys on previews
        for profile_key in ("RGB", "RGBW"):
            prof_obj = _find_ci_key(previews_obj, profile_key)
            if prof_obj is not None:
                _collect_from_leaf(prof_obj)
        for pref_key in _PREVIEW_LEAF_KEYS:
            val = _find_ci_key(previews_obj, pref_key)
            if isinstance(val, str):
                _collect(
                    val,
                    prefer_video=pref_key in _PREVIEW_VIDEO_KEYS and (_is_video_url(val) or _url_ext(val) == ""),
                    prefer_animated=pref_key in (*_PREVIEW_VIDEO_KEYS, "webp", "gif"),
                )

    # 6. Top-level fallback fields on item
    for vkey in ("video_url", "videoUrl", "mp4_url", "mp4Url", "previewVideo", "preview_video"):
        _collect(item.get(vkey), prefer_video=True, prefer_animated=True)
    for ikey in (
        "gif_url",
        "gifUrl",
        "preview_url",
        "previewUrl",
        "imageUrl",
        "image_url",
        "thumbnail_url",
        "thumbnailUrl",
        "thumbnail",
        "image",
        "icon",
    ):
        _collect(item.get(ikey))

    # 7. Always collect contentUrl / content.url as backup candidate for MEDIA effects
    cloud_type = str(item.get("type") or item.get("cloud_type") or "").upper()
    content_url = _safe_url(item.get("contentUrl"))
    if not content_url and isinstance(item.get("content"), dict):
        content_url = _safe_url(item["content"].get("url"))
    if content_url:
        c_ext = _url_ext(content_url)
        if cloud_type == "MEDIA" or c_ext in _ALLOWED_PREVIEW_EXTS:
            if content_url not in backup_content_urls:
                backup_content_urls.append(content_url)
            if c_ext in (".mp4", ".webm"):
                if content_url not in candidates_video:
                    candidates_video.append(content_url)
            elif c_ext in (".gif", ".webp") and not candidates_video:
                _collect(content_url, prefer_animated=True)

    # 8. Last-resort fallback ONLY if zero candidates exist: allow AWW
    if not candidates_image and not candidates_video and not backup_content_urls and isinstance(previews_obj, dict):
        def _collect_aww_only(node: Any, depth: int = 0) -> None:
            if depth > 4 or not isinstance(node, dict):
                return
            for layout_key in ("2d", "3d", "linear", "default"):
                layout_obj = _find_ci_key(node, layout_key)
                if isinstance(layout_obj, dict):
                    for aww_key in ("AWW", "W", "MONO"):
                        aww_obj = _find_ci_key(layout_obj, aww_key)
                        if aww_obj is not None:
                            _collect_from_leaf(aww_obj)
                            if candidates_image or candidates_video:
                                return
                    _collect_aww_only(layout_obj, depth + 1)
                    if candidates_image or candidates_video:
                        return
        _collect_aww_only(previews_obj)
        if candidates_image or candidates_video:
            used_aww = True

    all_candidates: list[str] = []
    seen_u: set[str] = set()
    for u in (*candidates_video, *candidates_image, *backup_content_urls):
        if u and u not in seen_u:
            seen_u.add(u)
            all_candidates.append(u)

    # Keep preview_url / video_url cleanly reflecting best animated candidate
    preview_url = candidates_image[0] if candidates_image else ""
    video_url = candidates_video[0] if candidates_video else ""
    profile_used = "AWW" if used_aww else ("RGB" if (preview_url or video_url or backup_content_urls) else "")
    return preview_url, video_url, profile_used, all_candidates


def _extract_preview_urls_with_profile(item: dict[str, Any]) -> tuple[str, str, str]:
    """Extract (preview_url, video_url, source_profile) strictly preferring RGB/RGBW/default over AWW/MONO."""
    p_url, v_url, profile_used, _ = _extract_all_preview_candidates(item)
    return p_url, v_url, profile_used


def _extract_preview_urls(item: dict[str, Any]) -> tuple[str, str]:
    """Extract (preview_url, video_url) strictly preferring RGB/RGBW/default over AWW."""
    p_url, v_url, _, _ = _extract_all_preview_candidates(item)
    return p_url, v_url


def _unwrap_effect_record(item: dict[str, Any]) -> dict[str, Any]:
    """Unwrap Twinkly Cloud StoreEffect wrappers (`{effect: {...}, owned, bundleOrder}`)."""
    inner = item.get("effect")
    if isinstance(inner, dict):
        merged = dict(inner)
        if "owned" in item and "owned" not in merged:
            merged["owned"] = item["owned"]
        if "bundleOrder" in item and "bundleOrder" not in merged:
            merged["bundleOrder"] = item["bundleOrder"]
        if not merged.get("category"):
            merged["category"] = "store"
        return merged
    return item


def _extract_cloud_effect_records(body: Any) -> list[dict[str, Any]]:
    """Extract list of raw effect dicts from any Twinkly Cloud effects/source or store response."""
    raw_list: list[Any] = []
    if isinstance(body, list):
        raw_list = body
    elif isinstance(body, dict):
        for key in ("effects", "storeEffects", "items", "data", "results"):
            sub = body.get(key)
            if isinstance(sub, list):
                raw_list = sub
                break
    return [_unwrap_effect_record(x) for x in raw_list if isinstance(x, dict)]


def _extract_cloud_bundles_from_body(body: Any) -> list[dict[str, Any]]:
    """Extract list of bundle dicts from GET /v4/effects/bundles."""
    if isinstance(body, list):
        return [x for x in body if isinstance(x, dict)]
    if isinstance(body, dict):
        for key in ("bundles", "items", "data", "results"):
            sub = body.get(key)
            if isinstance(sub, list):
                return [x for x in sub if isinstance(x, dict)]
    return []


def _safe_hex_color(val: Any) -> str:
    """Validate a #RRGGBB color string (returns '' if invalid)."""
    s = str(val or "").strip()
    if len(s) == 7 and s.startswith("#"):
        try:
            int(s[1:], 16)
            return s
        except ValueError:
            return ""
    return ""


def _extract_cloud_tags_from_body(body: Any) -> list[str]:
    """Extract tag/category names from /v2/effects/source/tags or /categories."""
    items: list[Any] = []
    if isinstance(body, list):
        items = body
    elif isinstance(body, dict):
        for key in ("tags", "categories", "items", "data", "results"):
            sub = body.get(key)
            if isinstance(sub, list):
                items = sub
                break
    out: list[str] = []
    for item in items:
        if isinstance(item, str):
            val = item.strip()
        elif isinstance(item, dict):
            val = str(item.get("name") or item.get("tag") or item.get("label") or item.get("id") or "").strip()
        else:
            val = ""
        if val:
            out.append(val)
    return out


def _build_next_page_url(origin: str, current_path: str, next_page: Any) -> str | None:
    """Resolve a Twinkly Cloud `next_page` token/URL safely on the same origin."""
    if not next_page:
        return None
    if isinstance(next_page, str):
        s = next_page.strip()
        if not s:
            return None
        if s.startswith("/"):
            return s
        if s.startswith(("http://", "https://")):
            sp = urlsplit(s)
            orig_sp = urlsplit(origin)
            if sp.netloc.lower() == orig_sp.netloc.lower():
                return f"{sp.path}?{sp.query}" if sp.query else sp.path
            return None
        # Numeric or cursor string
        sp = urlsplit(current_path)
        params = dict(parse_qsl(sp.query, keep_blank_values=True))
        if s.isdigit():
            params["page"] = s
        else:
            params["cursor"] = s
        return urlunsplit(("", "", sp.path, urlencode(params), ""))
    if isinstance(next_page, int) and next_page > 1:
        sp = urlsplit(current_path)
        params = dict(parse_qsl(sp.query, keep_blank_values=True))
        params["page"] = str(next_page)
        return urlunsplit(("", "", sp.path, urlencode(params), ""))
    return None


def _is_twinkly_host(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return (
        host == "twinkly.com"
        or host.endswith(".twinkly.com")
        or host == "illucere.com"
        or host.endswith(".illucere.com")
        or host == "ledworks.io"
        or host.endswith(".ledworks.io")
    )


class TwinklyCloudClient:
    """Client for Twinkly Cloud (/v1, /v2, /v3) & LAN discovery."""

    def __init__(self, session: aiohttp.ClientSession | None = None) -> None:
        self._session = session
        self._owns_session = session is None
        self._token: str | None = None
        self._refresh_token: str | None = None

    @property
    def token(self) -> str | None:
        return self._token

    @property
    def refresh_token(self) -> str | None:
        return self._refresh_token

    def set_token(self, token: str | None) -> None:
        self._token = token or None

    def set_refresh_token(self, refresh_token: str | None) -> None:
        self._refresh_token = refresh_token or None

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
                        rt = _extract_refresh_token(data)
                        if rt:
                            self._refresh_token = rt
                        return True
                else:
                    _LOGGER.debug("Twinkly Cloud /v2/auth returned HTTP %s", resp.status)
        except Exception as err:
            _LOGGER.debug("Twinkly cloud /v2/auth error: %s", err)
        return False

    async def refresh_access_token(self) -> bool:
        """Refresh Bearer access token via POST /v2/auth/refresh."""
        if not self._refresh_token:
            return False
        session = await self._ensure_session()
        try:
            async with session.post(
                f"{TWINKLY_CLOUD_BASE}/auth/refresh",
                json={"refreshToken": self._refresh_token},
                headers={"Accept": "application/json", "User-Agent": _CLOUD_USER_AGENT},
                timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0),
            ) as resp:
                if resp.status in (200, 201):
                    data = await resp.json(content_type=None)
                    token = _extract_token(data)
                    if token:
                        self._token = token
                        new_rt = _extract_refresh_token(data)
                        if new_rt:
                            self._refresh_token = new_rt
                        return True
                else:
                    _LOGGER.debug("Twinkly Cloud /v2/auth/refresh returned HTTP %s", resp.status)
        except Exception as err:
            _LOGGER.debug("Twinkly Cloud /v2/auth/refresh error: %s", err)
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
        """Fetch real Twinkly Cloud Effects Gallery, Store, Custom Uploads, Packs & Tags."""
        synced_at = datetime.now(timezone.utc).isoformat()
        if not self._token:
            return {
                "authenticated": False,
                "cloud_effects": [],
                "cloud_packs": [],
                "cloud_scenes": [],
                "cloud_tags": [],
                "synced_at": synced_at,
                "diagnostics": {
                    "endpoints_probed": {},
                    "ok_endpoints": {},
                    "found_effects": 0,
                    "found_packs": 0,
                    "found_tags": 0,
                    "found_scenes": 0,
                },
            }

        session = await self._ensure_session()
        headers = self._cloud_headers()
        origin = TWINKLY_CLOUD_BASE[:-3] if TWINKLY_CLOUD_BASE.endswith("/v2") else TWINKLY_CLOUD_ORIGIN
        sem = asyncio.Semaphore(6)

        probed_status: dict[str, int] = {}
        ok_endpoints: dict[str, dict[str, Any]] = {}
        payloads: dict[str, Any] = {}
        paginated_effects: dict[str, list[dict[str, Any]]] = {}

        async def _get_json(full_path: str) -> tuple[int, Any]:
            url = f"{origin}{full_path}"
            try:
                async with session.get(
                    url,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=12.0, connect=4.0, sock_read=10.0),
                ) as resp:
                    status = resp.status
                    if status != 200:
                        return status, None
                    try:
                        data = await resp.json(content_type=None)
                        return status, data
                    except Exception:
                        return status, None
            except Exception:
                return 0, None

        def _record_ok(full_path: str, data: Any, count_override: int | None = None) -> None:
            if isinstance(data, list):
                sample = data[0] if data and isinstance(data[0], dict) else {}
                p_url, v_url = _extract_preview_urls(sample) if sample else ("", "")
                ok_endpoints[full_path] = {
                    "count": count_override if count_override is not None else len(data),
                    "top_keys": ["<list>"],
                    "sample_keys": sorted(str(k) for k in sample.keys())[:25],
                    "sample_name": str(sample.get("name") or sample.get("title") or "")[:40],
                    "sample_preview_ext": _url_ext(v_url or p_url),
                }
            elif isinstance(data, dict):
                sample: dict[str, Any] = {}
                count = 1
                for k in ("effects", "movies", "packs", "tags", "categories", "scenes", "installations", "items", "data", "objects", "devices"):
                    sub = data.get(k)
                    if isinstance(sub, list):
                        count = len(sub)
                        if sub and isinstance(sub[0], dict):
                            sample = sub[0]
                        break
                p_url, v_url = _extract_preview_urls(sample) if sample else ("", "")
                ok_endpoints[full_path] = {
                    "count": count_override if count_override is not None else count,
                    "top_keys": sorted(str(k) for k in data.keys())[:25],
                    "sample_keys": sorted(str(k) for k in sample.keys())[:25],
                    "sample_name": str(sample.get("name") or sample.get("title") or "")[:40],
                    "sample_preview_ext": _url_ext(v_url or p_url),
                }

        async def _probe_path(full_path: str) -> None:
            async with sem:
                status, data = await _get_json(full_path)
                probed_status[full_path] = status
                if status == 200 and data is not None:
                    payloads[full_path] = data
                    _record_ok(full_path, data)

        async def _fetch_effects_paginated(initial_path: str) -> None:
            async with sem:
                collected: list[dict[str, Any]] = []
                seen_pages: set[str] = set()
                curr_path: str | None = initial_path
                first_data: Any = None
                first_status = 0
                for page_num in range(20):
                    if not curr_path or curr_path in seen_pages:
                        break
                    seen_pages.add(curr_path)
                    status, data = await _get_json(curr_path)
                    if page_num == 0:
                        first_status = status
                        first_data = data
                        probed_status[initial_path] = status
                    if status != 200 or data is None:
                        break
                    batch = _extract_cloud_effect_records(data)
                    if batch:
                        collected.extend(batch)
                    if isinstance(data, dict):
                        nxt = data.get("next_page") or data.get("nextPage")
                        if nxt:
                            curr_path = _build_next_page_url(origin, curr_path, nxt)
                            continue
                        # Also support limit/total/page pagination if explicitly indicated without next_page
                        total = data.get("count") or data.get("total")
                        if isinstance(total, int) and total > len(collected) and batch:
                            sp = urlsplit(curr_path)
                            params = dict(parse_qsl(sp.query, keep_blank_values=True))
                            curr_page = int(params.get("page") or 1)
                            if curr_page < 20 and len(batch) >= 20:
                                params["page"] = str(curr_page + 1)
                                curr_path = urlunsplit(("", "", sp.path, urlencode(params), ""))
                                continue
                    break
                if first_status == 200 and first_data is not None:
                    payloads[initial_path] = first_data
                    paginated_effects[initial_path] = collected
                    _record_ok(initial_path, first_data, count_override=len(collected))

        # Probe real verified Twinkly Cloud endpoints in parallel (v4 first for HD .mp4/.gif previews)
        effect_sources = [
            "/v4/effects/source?custom=all&fields=meta",
            "/v4/effects/source?category=custom&all=true&fields=meta",
            "/v4/effects/source?all=true&fields=meta",
            "/v4/effects/source/store?page=1&limit=100",
            "/v4/effects/source/shared/top?from=0&limit=50",
            "/v4/effects/source?searchMode=and&all=true&category=store&fields=meta",
            "/v4/effects/source?all=true&category=store",
            "/v2/effects/source?searchMode=and&all=true&category=store",
            "/v2/effects/source?all=true",
        ]
        meta_endpoints = [
            "/v2/users/me",
            "/v2/devices",
            "/v2/objects",
            "/v3/installations",
            "/v4/effects/bundles?page=1&limit=50",
        ]
        await asyncio.gather(
            *(_fetch_effects_paginated(p) for p in effect_sources),
            *(_probe_path(p) for p in meta_endpoints),
        )

        # Fetch missing bundle details for official Twinkly bundles (up to 25)
        raw_bundles = _extract_cloud_bundles_from_body(
            payloads.get("/v4/effects/bundles?page=1&limit=50")
        )
        bundle_details_by_id: dict[str, dict[str, Any]] = {}

        async def _enrich_bundle(b_obj: dict[str, Any]) -> None:
            bid = str(b_obj.get("id") or b_obj.get("uuid") or "").strip()
            if not bid:
                return
            merged_b = dict(b_obj)
            has_effs = isinstance(merged_b.get("effects"), list) and len(merged_b["effects"]) > 0
            if not has_effs:
                async with sem:
                    st, b_data = await _get_json(f"/v4/effects/bundles/{bid}")
                    if st == 200 and isinstance(b_data, dict):
                        detail_b = b_data.get("bundle") if isinstance(b_data.get("bundle"), dict) else b_data
                        if isinstance(detail_b, dict):
                            for k, v in detail_b.items():
                                if v is not None and (k == "effects" or not merged_b.get(k)):
                                    merged_b[k] = v
            bundle_details_by_id[bid] = merged_b

        if raw_bundles:
            await asyncio.gather(*(_enrich_bundle(b) for b in raw_bundles[:25]))

        # Fetch scenes for discovered installations via /v3/installations/{id}/scenes
        inst_body_raw = payloads.get("/v3/installations")
        inst_list_raw = (
            inst_body_raw
            if isinstance(inst_body_raw, list)
            else (
                inst_body_raw.get("installations") or inst_body_raw.get("data") or []
                if isinstance(inst_body_raw, dict)
                else []
            )
        )
        inst_scenes_by_id: dict[str, list[dict[str, Any]]] = {}

        async def _fetch_inst_scenes(inst_id: str) -> None:
            async with sem:
                st, sc_data = await _get_json(f"/v3/installations/{inst_id}/scenes")
                if st != 200 or sc_data is None:
                    return
                sc_list = (
                    sc_data
                    if isinstance(sc_data, list)
                    else (
                        sc_data.get("scenes") or sc_data.get("items") or sc_data.get("data") or []
                        if isinstance(sc_data, dict)
                        else []
                    )
                )
                if isinstance(sc_list, list):
                    inst_scenes_by_id[inst_id] = [s for s in sc_list if isinstance(s, dict)]

        inst_ids = [
            str(inst.get("id") or inst.get("uuid") or "").strip()
            for inst in (inst_list_raw if isinstance(inst_list_raw, list) else [])
            if isinstance(inst, dict) and str(inst.get("id") or inst.get("uuid") or "").strip()
        ][:10]
        if inst_ids:
            await asyncio.gather(*(_fetch_inst_scenes(iid) for iid in inst_ids))

        # Merge raw effect records, preferring /v4/effects/source and animated .gif/.webp/.mp4 previews
        merged_raw_by_uuid: dict[str, dict[str, Any]] = {}
        ordered_uuids: list[str] = []

        def _merge_tags(existing: Any, incoming: Any) -> list[str]:
            out: list[str] = []
            seen_l: set[str] = set()
            for src in (existing, incoming):
                raw_list = src.split(",") if isinstance(src, str) else (src if isinstance(src, list) else [])
                for t in raw_list:
                    tv = str(t.get("name") if isinstance(t, dict) else t).strip()
                    if tv and tv.lower() not in seen_l:
                        seen_l.add(tv.lower())
                        out.append(tv)
            return out

        def _preview_rank(rec: dict[str, Any]) -> int:
            p_u, v_u, _, _ = _extract_all_preview_candidates(rec)
            if v_u and _url_ext(v_u) in (".mp4", ".webm"):
                return 4
            if v_u:
                return 3
            ext = _url_ext(p_u)
            if ext == ".webp":
                return 3
            if ext == ".gif":
                return 2
            if p_u:
                return 1
            return 0

        def _ingest_raw_effect(raw_item: dict[str, Any], *, source_path: str = "") -> str:
            item = _unwrap_effect_record(raw_item)
            raw_id = str(
                item.get("uuid")
                or item.get("id")
                or item.get("uniqueId")
                or item.get("unique_id")
                or item.get("uid")
                or ""
            ).strip()
            if not raw_id:
                return ""
            is_shared_src = "/shared/top" in source_path
            if raw_id not in merged_raw_by_uuid:
                rec = dict(item)
                if is_shared_src:
                    rec["tags"] = _merge_tags(rec.get("tags"), ["Community"])
                    if not rec.get("category"):
                        rec["category"] = "shared"
                merged_raw_by_uuid[raw_id] = rec
                ordered_uuids.append(raw_id)
            else:
                existing = merged_raw_by_uuid[raw_id]
                # Keep /v4 fields as primary; backfill missing tags/previews/meta
                incoming_tags = _merge_tags(
                    item.get("tags") or item.get("categories"),
                    ["Community"] if is_shared_src else [],
                )
                combined_tags = _merge_tags(
                    existing.get("tags") or existing.get("categories"),
                    incoming_tags,
                )
                if combined_tags:
                    existing["tags"] = combined_tags
                if _preview_rank(item) > _preview_rank(existing):
                    if item.get("previews"):
                        existing["previews"] = item["previews"]
                    for pk in ("imageUrl", "image_url", "previewUrl", "preview_url", "videoUrl", "video_url", "gifUrl", "gif_url", "thumbnailUrl", "thumbnail_url"):
                        if item.get(pk):
                            existing[pk] = item[pk]
                elif not existing.get("previews") and item.get("previews"):
                    existing["previews"] = item["previews"]
                for fill_k in (
                    "contentUrl", "content",
                    "imageUrl", "previewUrl", "preview_url", "videoUrl", "video_url",
                    "gifUrl", "thumbnailUrl", "layoutTypes", "layoutType", "geometryType",
                    "userAttributes", "ledProfiles", "section", "category", "type",
                    "fps", "duration", "description", "packId", "pack_id",
                ):
                    if not existing.get(fill_k) and item.get(fill_k):
                        existing[fill_k] = item[fill_k]
            return raw_id

        for src_path in effect_sources:
            for item in paginated_effects.get(src_path, []):
                _ingest_raw_effect(item, source_path=src_path)

        # Also merge any inline effect objects returned by /v4/effects/bundles
        for b_obj in bundle_details_by_id.values():
            for be in b_obj.get("effects") or []:
                if isinstance(be, dict):
                    _ingest_raw_effect(be)

        # Enrich /v2-only or static/missing records via GET /v4/effects/source/{uuid}?fields=meta
        detail_candidates = [
            uid for uid in ordered_uuids if _preview_rank(merged_raw_by_uuid[uid]) <= 1
        ][:80]
        v4_detail_probed = 0
        v4_detail_enriched = 0

        async def _enrich_one_v4(raw_uuid: str) -> None:
            nonlocal v4_detail_probed, v4_detail_enriched
            async with sem:
                v4_detail_probed += 1
                status, data = await _get_json(f"/v4/effects/source/{raw_uuid}?fields=meta")
                if status != 200 or not isinstance(data, dict):
                    return
                detail = data.get("effect") if isinstance(data.get("effect"), dict) else data
                if not isinstance(detail, dict):
                    return
                existing = merged_raw_by_uuid[raw_uuid]
                before_rank = _preview_rank(existing)
                for k in ("previews", "content", "contentUrl", "defaultParams", "geometryType", "userAttributes"):
                    if detail.get(k) and (k == "previews" and _preview_rank(detail) > before_rank or not existing.get(k)):
                        existing[k] = detail[k]
                if detail.get("tags"):
                    existing["tags"] = _merge_tags(existing.get("tags"), detail.get("tags"))
                for k in ("ledProfiles", "layoutTypes", "type", "category", "fps", "duration", "description"):
                    if not existing.get(k) and detail.get(k):
                        existing[k] = detail[k]
                if _preview_rank(existing) > before_rank:
                    v4_detail_enriched += 1

        if detail_candidates:
            await asyncio.gather(*(_enrich_one_v4(uid) for uid in detail_candidates))

        cloud_effects: list[dict[str, Any]] = []
        discovered_tag_names: list[str] = []
        seen_tag_l: set[str] = set()

        def _add_tag_name(tname: str) -> None:
            clean = str(tname or "").strip()
            if clean and clean.lower() not in seen_tag_l:
                seen_tag_l.add(clean.lower())
                discovered_tag_names.append(clean)

        for raw_uuid in ordered_uuids:
            item = merged_raw_by_uuid[raw_uuid]
            eff_id = f"cloud_{raw_uuid}"
            name = str(item.get("name") or item.get("title") or f"Cloud Effect {raw_uuid[:6]}")
            cloud_type = str(item.get("type") or "MEDIA").upper()
            cloud_category = str(item.get("category") or "").strip().lower()
            cloud_section = str(item.get("section") or "").strip().lower()
            user_attrs = item.get("userAttributes") if isinstance(item.get("userAttributes"), dict) else {}
            is_user_custom = bool(
                cloud_category == "custom"
                or cloud_section == "custom"
                or user_attrs.get("custom")
            )
            cloud_favorite = bool(
                user_attrs.get("preferred")
                or user_attrs.get("favorite")
                or user_attrs.get("isFavorite")
            )
            geometry_type = str(item.get("geometryType") or item.get("geometry_type") or "").strip().lower()

            led_profiles_raw = item.get("ledProfiles") or item.get("led_profiles") or []
            led_profiles = (
                [str(p).upper() for p in led_profiles_raw if p]
                if isinstance(led_profiles_raw, list)
                else []
            )
            layout_types_raw = item.get("layoutTypes") or item.get("layout_types") or []
            if isinstance(layout_types_raw, list):
                layout_types = [str(lt).lower() for lt in layout_types_raw if lt]
            elif isinstance(layout_types_raw, str) and layout_types_raw.strip():
                layout_types = [layout_types_raw.strip().lower()]
            else:
                layout_types = []
            singular_layout = item.get("layoutType") or item.get("layout_type")
            if isinstance(singular_layout, str) and singular_layout.strip():
                sl = singular_layout.strip().lower()
                if sl not in layout_types:
                    layout_types.append(sl)

            tags = _merge_tags(item.get("tags") or item.get("categories") or [], [])
            if is_user_custom and "custom" not in {t.lower() for t in tags}:
                tags.append("Custom")
            elif cloud_category == "store" and not tags:
                tags.append("Store")
            for tn in tags:
                _add_tag_name(tn)

            cat = str(tags[0] if tags else (cloud_category.title() if cloud_category else "Cloud"))
            preview_url, video_url, _, all_candidates = _extract_all_preview_candidates(item)
            remote_preview_url = video_url or preview_url

            created = str(
                item.get("created") or item.get("created_at") or item.get("createdAt") or item.get("updated") or synced_at
            )[:10]
            pack_id = item.get("pack_id") or item.get("packId")
            preset = _guess_preset_for_cloud_effect(name, tags)
            rstyle = _guess_render_style(preset, preview_url or video_url, item)
            compatibility = layout_types if layout_types else ["all"]

            cloud_effects.append(
                {
                    "id": eff_id,
                    "cloud_uuid": raw_uuid,
                    "name": name,
                    "category": cat,
                    "cloud_type": cloud_type,
                    "cloud_category": cloud_category,
                    "cloud_section": cloud_section,
                    "is_user_custom": is_user_custom,
                    "cloud_favorite": cloud_favorite,
                    "geometry_type": geometry_type,
                    "led_profiles": led_profiles,
                    "layout_types": layout_types,
                    "preset": preset,
                    "tags": tags or ["Ambience"],
                    "pack_id": f"cloud_pack_{pack_id}" if pack_id else None,
                    "created_at": created,
                    "compatibility": compatibility,
                    "source": "cloud",
                    "render_style": rstyle,
                    "preview_res": 160 if rstyle == "fine_particles" else (24 if rstyle == "pixel_matrix" else 96),
                    "preview_url": preview_url,
                    "video_url": video_url,
                    "remote_preview_url": remote_preview_url,
                    "preview_candidates": all_candidates,
                    "fps": int(item.get("fps") or 20),
                    "duration": float(item.get("duration") or 6.0),
                    "params": {
                        "speed": 1.0,
                        "scale": 1.0,
                        "primary_color": "#ff007f",
                        "secondary_color": "#00e5ff",
                        "tertiary_color": "#7c00ff",
                    },
                    "description": str(
                        item.get("description")
                        or (
                            "Личный загруженный эффект из облака Twinkly"
                            if is_user_custom
                            else "Эффект синхронизирован из облака Twinkly"
                        )
                    ),
                }
            )

        # Auto-generate real Cloud Packs from synced cloud_effects grouped by real tags
        pack_presets: dict[str, tuple[str, str]] = {
            "christmas": ("Christmas", "linear-gradient(135deg, #450a0a 0%, #dc2626 55%, #166534 100%)"),
            "frozen": ("Frozen", "linear-gradient(135deg, #0f172a 0%, #1d4ed8 55%, #38bdf8 100%)"),
            "halloween": ("Halloween", "linear-gradient(135deg, #2e1065 0%, #ea580c 60%, #facc15 100%)"),
            "gaming": ("Gaming", "linear-gradient(135deg, #09090b 0%, #7c3aed 55%, #00f0ff 100%)"),
            "pixelart": ("Pixel Art", "linear-gradient(135deg, #1e1b4b 0%, #e11d48 55%, #facc15 100%)"),
            "celebration": ("Celebration", "linear-gradient(135deg, #3b0764 0%, #ec4899 55%, #f59e0b 100%)"),
            "ambience": ("Ambience", "linear-gradient(135deg, #064e3b 0%, #0284c7 55%, #7e22ce 100%)"),
            "art": ("Art", "linear-gradient(135deg, #311042 0%, #db2777 50%, #06b6d4 100%)"),
            "3d": ("3D Effects", "linear-gradient(135deg, #0f172a 0%, #6366f1 55%, #06b6d4 100%)"),
            "advent": ("Advent", "linear-gradient(135deg, #451a03 0%, #ea580c 55%, #fde047 100%)"),
            "10years": ("10Years Gold", "linear-gradient(135deg, #451a03 0%, #d97706 55%, #fef08a 100%)"),
            "2024": ("Collection 2024", "linear-gradient(135deg, #1e1b4b 0%, #4f46e5 55%, #38bdf8 100%)"),
            "2025": ("Collection 2025", "linear-gradient(135deg, #3b0764 0%, #a855f7 55%, #ec4899 100%)"),
            "store": ("Twinkly Store", "linear-gradient(135deg, #082f49 0%, #0284c7 55%, #6366f1 100%)"),
        }
        cloud_packs: list[dict[str, Any]] = []
        seen_pack_ids: set[str] = set()

        # Dedicated pack for user's personal cloud uploads
        custom_ids = [e["id"] for e in cloud_effects if e.get("is_user_custom")]
        if custom_ids:
            cloud_packs.append(
                {
                    "id": "cloud_pack_my_uploads",
                    "name": "Мои облачные эффекты",
                    "category": "Custom",
                    "description": f"Ваши личные загруженные эффекты из облака ({len(custom_ids)} шт.)",
                    "accent_gradient": "linear-gradient(135deg, #451a03 0%, #f59e0b 55%, #ec4899 100%)",
                    "effect_ids": custom_ids,
                    "source": "cloud",
                }
            )
            seen_pack_ids.add("cloud_pack_my_uploads")

        # Official Twinkly Cloud Bundles from /v4/effects/bundles
        found_official_bundles = 0
        known_effect_ids = {e["id"] for e in cloud_effects}
        sorted_bundles = sorted(
            bundle_details_by_id.items(),
            key=lambda kv: (int(kv[1].get("order") or 0), str(kv[1].get("name") or "")),
        )
        for bid, b_obj in sorted_bundles:
            b_eff_ids: list[str] = []
            seen_be: set[str] = set()
            for be in b_obj.get("effects") or []:
                if isinstance(be, str):
                    ru = be.strip()
                elif isinstance(be, dict):
                    inner = _unwrap_effect_record(be)
                    ru = str(inner.get("uuid") or inner.get("id") or "").strip()
                else:
                    ru = ""
                if not ru:
                    continue
                eid = f"cloud_{ru}"
                if eid in known_effect_ids and eid not in seen_be:
                    seen_be.add(eid)
                    b_eff_ids.append(eid)
            if not b_eff_ids:
                continue
            pid = f"cloud_bundle_{bid}"
            if pid in seen_pack_ids:
                continue
            seen_pack_ids.add(pid)
            b_tags = _merge_tags(b_obj.get("tags") or [], [])
            theme = _safe_hex_color(b_obj.get("themeColor"))
            grad = (
                f"linear-gradient(135deg, #0d0a1a 0%, {theme} 100%)"
                if theme
                else "linear-gradient(135deg, #082f49 0%, #6366f1 55%, #ec4899 100%)"
            )
            cloud_packs.append(
                {
                    "id": pid,
                    "name": str(b_obj.get("name") or f"Bundle {bid[:6]}"),
                    "category": str(b_tags[0] if b_tags else "Store"),
                    "description": str(
                        b_obj.get("description")
                        or f"Официальный набор Twinkly ({len(b_eff_ids)} шт.)"
                    ),
                    "accent_gradient": grad,
                    "effect_ids": b_eff_ids,
                    "source": "cloud_bundle",
                    "official_bundle": True,
                }
            )
            found_official_bundles += 1

        tag_buckets: dict[str, tuple[str, list[str]]] = {}
        for eff in cloud_effects:
            for tn in eff.get("tags") or []:
                key_l = tn.lower()
                if key_l == "custom":
                    continue
                if key_l not in tag_buckets:
                    tag_buckets[key_l] = (tn, [])
                if eff["id"] not in tag_buckets[key_l][1]:
                    tag_buckets[key_l][1].append(eff["id"])

        for key_l, (display_tag, eids) in sorted(tag_buckets.items(), key=lambda kv: (-len(kv[1][1]), kv[0])):
            if len(eids) < 2:
                continue
            slug = "".join(ch if ch.isalnum() else "_" for ch in key_l).strip("_") or "tag"
            pid = f"cloud_pack_{slug}"
            if pid in seen_pack_ids:
                continue
            seen_pack_ids.add(pid)
            pack_name, grad = pack_presets.get(
                key_l,
                (display_tag, "linear-gradient(135deg, #1e1b4b 0%, #6366f1 55%, #ec4899 100%)"),
            )
            cloud_packs.append(
                {
                    "id": pid,
                    "name": pack_name,
                    "category": display_tag,
                    "description": f"Реальные облачные эффекты по тегу «{display_tag}» ({len(eids)} шт.)",
                    "accent_gradient": grad,
                    "effect_ids": eids,
                    "source": "cloud",
                }
            )

        cloud_scenes: list[dict[str, Any]] = []
        seen_scene_ids: set[str] = set()

        def _add_scene_obj(sc: dict[str, Any]) -> None:
            sname = str(sc.get("name") or sc.get("title") or "").strip()
            if not sname:
                return
            sid = str(sc.get("id") or sc.get("uuid") or sname)
            if sid in seen_scene_ids:
                return
            seen_scene_ids.add(sid)
            cloud_scenes.append({"id": sid, "name": sname, "source": "cloud"})

        if isinstance(inst_list_raw, list):
            for inst in inst_list_raw:
                if not isinstance(inst, dict):
                    continue
                for sc in inst.get("scenes") or []:
                    if isinstance(sc, dict):
                        _add_scene_obj(sc)
        for sc_list in inst_scenes_by_id.values():
            for sc in sc_list:
                _add_scene_obj(sc)

        cloud_tags: list[dict[str, str]] = [
            {"id": tn, "label": tn, "icon": "✨" if tn.lower() == "custom" else "🏷"}
            for tn in discovered_tag_names
        ]

        non_zero = [s for s in probed_status.values() if s > 0]
        has_auth_error = any(s in (401, 403) for s in non_zero)
        has_ok = any(s == 200 for s in non_zero)
        token_expired = bool(has_auth_error and not has_ok)
        auth_ok = bool(not token_expired and (not non_zero or any(s not in (401, 403) for s in non_zero)))

        categories_found = sorted({str(e.get("cloud_category") or "") for e in cloud_effects if e.get("cloud_category")})
        types_found = sorted({str(e.get("cloud_type") or "") for e in cloud_effects if e.get("cloud_type")})
        with_gif_preview = sum(1 for e in cloud_effects if _url_ext(str(e.get("preview_url") or "")) == ".gif")
        with_video_preview = sum(1 for e in cloud_effects if e.get("video_url"))
        with_any_preview = sum(1 for e in cloud_effects if e.get("preview_url") or e.get("video_url"))
        user_custom_count = sum(1 for e in cloud_effects if e.get("is_user_custom"))

        custom_effects_sample: list[dict[str, Any]] = []
        static_or_missing_sample: list[dict[str, Any]] = []
        aww_fallback_count = 0
        for eff in cloud_effects:
            raw_rec = merged_raw_by_uuid.get(str(eff.get("cloud_uuid") or "")) or {}
            _, _, p_prof, all_cands = _extract_all_preview_candidates(raw_rec)
            if p_prof == "AWW":
                aww_fallback_count += 1
            p_raw = raw_rec.get("previews")
            p_keys = sorted(str(k) for k in p_raw.keys())[:10] if isinstance(p_raw, dict) else []
            raw_cu = _safe_url(raw_rec.get("contentUrl"))
            if not raw_cu and isinstance(raw_rec.get("content"), dict):
                raw_cu = _safe_url(raw_rec["content"].get("url"))
            p_ext = _url_ext(str(eff.get("preview_url") or ""))
            v_ext = _url_ext(str(eff.get("video_url") or ""))
            sample_entry = {
                "name": str(eff.get("name") or "")[:40],
                "type": str(eff.get("cloud_type") or ""),
                "category": str(eff.get("cloud_category") or ""),
                "preview_ext": p_ext,
                "video_ext": v_ext,
                "previews_keys": p_keys,
                "previews_shape": _summarize_previews_shape(p_raw),
                "has_content_url": bool(raw_cu),
                "content_url_ext": _url_ext(raw_cu) if raw_cu else "",
                "candidates_count": len(all_cands),
            }
            if eff.get("is_user_custom") and len(custom_effects_sample) < 40:
                custom_effects_sample.append(sample_entry)
            is_animated = p_ext in (".gif", ".webp") or v_ext in (".mp4", ".webm")
            if not is_animated and len(static_or_missing_sample) < 20:
                static_or_missing_sample.append(sample_entry)

        diagnostics: dict[str, Any] = {
            "endpoints_probed": probed_status,
            "ok_endpoints": ok_endpoints,
            "found_effects": len(cloud_effects),
            "found_packs": len(cloud_packs),
            "found_official_bundles": found_official_bundles,
            "found_tags": len(cloud_tags),
            "found_scenes": len(cloud_scenes),
            "with_gif_preview": with_gif_preview,
            "with_video_preview": with_video_preview,
            "with_any_preview": with_any_preview,
            "aww_fallback_count": aww_fallback_count,
            "v4_detail_probed": v4_detail_probed,
            "v4_detail_enriched": v4_detail_enriched,
            "user_custom_count": user_custom_count,
            "categories_found": categories_found,
            "types_found": types_found,
            "custom_effects_sample": custom_effects_sample,
            "static_or_missing_sample": static_or_missing_sample,
            "token_expired": token_expired,
        }
        if verbose_log:
            _LOGGER.warning(
                "Twinkly Cloud catalog discovery: auth_ok=%s ok_endpoints=%s effects=%d gif=%d any_preview=%d custom=%d packs=%d tags=%d scenes=%d",
                auth_ok,
                list(ok_endpoints.keys()),
                len(cloud_effects),
                with_gif_preview,
                with_any_preview,
                user_custom_count,
                len(cloud_packs),
                len(cloud_tags),
                len(cloud_scenes),
            )

        return {
            "authenticated": auth_ok,
            "token_expired": token_expired,
            "cloud_effects": cloud_effects,
            "cloud_packs": cloud_packs,
            "cloud_scenes": cloud_scenes,
            "cloud_tags": cloud_tags,
            "synced_at": synced_at,
            "diagnostics": diagnostics,
        }

    async def download_preview_with_reason(
        self,
        url: str,
        *,
        max_bytes: int = 25 * 1024 * 1024,
    ) -> tuple[bytes | None, str, str]:
        """Download a remote preview image/GIF/WebP/MP4 safely.

        Returns (data_or_None, ext, error_reason). Requests WITHOUT Authorization first
        (AWS S3/CloudFront presigned URLs reject extra Authorization headers with HTTP 400).
        Retries WITH Bearer token only on 401/403 when host belongs to *.twinkly.com / *.illucere.com / *.ledworks.io.
        """
        clean_url = _safe_url(url)
        if not clean_url:
            return None, "", "invalid_url"
        session = await self._ensure_session()
        base_headers = {"User-Agent": _CLOUD_USER_AGENT}
        attempts: list[dict[str, str]] = [base_headers]
        if self._token and _is_twinkly_host(clean_url):
            attempts.append(
                {**base_headers, "Authorization": f"Bearer {self._token}"}
            )

        last_reason = "net_err"
        for idx, req_headers in enumerate(attempts):
            try:
                async with session.get(
                    clean_url,
                    headers=req_headers,
                    timeout=aiohttp.ClientTimeout(total=30.0, connect=5.0, sock_read=25.0),
                ) as resp:
                    if resp.status in (401, 403) and idx == 0 and len(attempts) > 1:
                        last_reason = f"http_{resp.status}"
                        continue
                    if resp.status != 200:
                        return None, "", f"http_{resp.status}"
                    cl = resp.headers.get("Content-Length")
                    if cl and cl.isdigit() and int(cl) > max_bytes:
                        return None, "", "too_large"
                    ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                    data = await resp.read()
                    if not data:
                        return None, "", "empty"
                    if len(data) > max_bytes:
                        return None, "", "too_large"
                    ext = _PREVIEW_CONTENT_TYPE_EXT.get(ctype) or _url_ext(clean_url) or _sniff_media_ext(data)
                    if ext not in _ALLOWED_PREVIEW_EXTS:
                        return None, "", "bad_type"
                    return data, ext, ""
            except Exception as err:
                _LOGGER.debug("Preview download failed for %s: %s", clean_url, err)
                last_reason = "net_err"
                return None, "", last_reason
        return None, "", last_reason

    async def download_preview(
        self,
        url: str,
        *,
        max_bytes: int = 25 * 1024 * 1024,
    ) -> tuple[bytes, str] | None:
        """Download a remote preview image/GIF/WebP/MP4 safely (compat wrapper)."""
        data, ext, _ = await self.download_preview_with_reason(url, max_bytes=max_bytes)
        if data is None:
            return None
        return data, ext

    async def fetch_effect_preview(
        self,
        source_uuid: str,
        *,
        max_bytes: int = 25 * 1024 * 1024,
    ) -> tuple[bytes | None, str, str, list[str]]:
        """Query GET /v4/effects/source/preview/{uuid}.

        Returns (media_bytes_or_None, ext, error_reason, candidate_urls).
        Handles both direct media binary responses and JSON payloads containing preview URLs.
        """
        if not self._token or not source_uuid:
            return None, "", "missing_auth", []
        session = await self._ensure_session()
        origin = TWINKLY_CLOUD_BASE[:-3] if TWINKLY_CLOUD_BASE.endswith("/v2") else TWINKLY_CLOUD_ORIGIN
        url = f"{origin}/v4/effects/source/preview/{source_uuid}"
        try:
            async with session.get(
                url,
                headers=self._cloud_headers(),
                timeout=aiohttp.ClientTimeout(total=20.0, connect=4.0, sock_read=15.0),
            ) as resp:
                if resp.status != 200:
                    return None, "", f"http_{resp.status}", []
                cl = resp.headers.get("Content-Length")
                if cl and cl.isdigit() and int(cl) > max_bytes:
                    return None, "", "too_large", []
                ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                data = await resp.read()
                if not data:
                    return None, "", "empty", []
                if len(data) > max_bytes:
                    return None, "", "too_large", []
                if ctype == "application/json" or data.lstrip()[:1] in (b"{", b"["):
                    try:
                        parsed = json.loads(data.decode("utf-8", errors="replace"))
                    except Exception:
                        return None, "", "bad_json", []
                    urls: list[str] = []
                    if isinstance(parsed, dict):
                        _, _, _, extracted = _extract_all_preview_candidates(
                            {"previews": parsed} if "previews" not in parsed else parsed
                        )
                        urls.extend(extracted)
                        for direct_k in ("animated", "mp4", "video", "gif", "webp", "static", "url", "previewUrl", "preview_url"):
                            su = _safe_url(parsed.get(direct_k))
                            if su and su not in urls:
                                urls.append(su)
                    elif isinstance(parsed, list):
                        for entry in parsed:
                            su = _safe_url(entry)
                            if su and su not in urls:
                                urls.append(su)
                    return None, "", "" if urls else "empty", urls
                ext = _PREVIEW_CONTENT_TYPE_EXT.get(ctype) or _sniff_media_ext(data)
                if ext in _ALLOWED_PREVIEW_EXTS:
                    return data, ext, "", []
                return None, "", "bad_type", []
        except Exception as err:
            _LOGGER.debug("fetch_effect_preview failed for %s: %s", source_uuid, err)
            return None, "", "net_err", []

    async def set_effect_favorite(self, source_uuid: str, preferred: bool) -> bool:
        """Update Twinkly Cloud favorite state via PUT /v4/effects/source/{uuid}/user."""
        if not self._token or not source_uuid:
            return False
        session = await self._ensure_session()
        origin = TWINKLY_CLOUD_BASE[:-3] if TWINKLY_CLOUD_BASE.endswith("/v2") else TWINKLY_CLOUD_ORIGIN
        try:
            async with session.put(
                f"{origin}/v4/effects/source/{source_uuid}/user",
                json={"preferred": bool(preferred)},
                headers={**self._cloud_headers(), "Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0),
            ) as resp:
                return resp.status in (200, 201, 204)
        except Exception as err:
            _LOGGER.debug("set_effect_favorite failed for %s: %s", source_uuid, err)
            return False

    async def associate_store_effect(self, source_uuid: str) -> bool:
        """Claim/associate a store effect to the user's account via POST /v4/effects/source/{uuid}/user."""
        if not self._token or not source_uuid:
            return False
        session = await self._ensure_session()
        origin = TWINKLY_CLOUD_BASE[:-3] if TWINKLY_CLOUD_BASE.endswith("/v2") else TWINKLY_CLOUD_ORIGIN
        try:
            async with session.post(
                f"{origin}/v4/effects/source/{source_uuid}/user",
                json={},
                headers={**self._cloud_headers(), "Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=10.0, connect=4.0, sock_read=8.0),
            ) as resp:
                return resp.status in (200, 201, 204)
        except Exception as err:
            _LOGGER.debug("associate_store_effect failed for %s: %s", source_uuid, err)
            return False

    async def compile_cloud_effect(
        self,
        *,
        source_uuid: str,
        coordinates: list[Any],
        led_profile: str = "RGB",
        fps: int = 20,
        fit_mode: str = "cover",
        layout_source: str = "2d",
        geometry: str | None = None,
        cloud_type: str = "MEDIA",
        capacity: int = 10000,
        timeout_seconds: float = 90.0,
    ) -> tuple[bytes, int, int, str]:
        """Compile a Twinkly Cloud effect for a specific layout via /v3/effects/build/inline.

        Returns (raw_frames_bytes, frames_count, out_fps, compiled_id).
        """
        if not self._token:
            raise RuntimeError("Twinkly Cloud token is missing")
        if not source_uuid:
            raise ValueError("source_uuid is required")
        if not coordinates:
            raise ValueError("coordinates are required for cloud compilation")

        session = await self._ensure_session()
        headers = self._cloud_headers()
        origin = TWINKLY_CLOUD_BASE[:-3] if TWINKLY_CLOUD_BASE.endswith("/v2") else TWINKLY_CLOUD_ORIGIN

        coord_list: list[dict[str, float]] = []
        for c in coordinates:
            if isinstance(c, dict):
                coord_list.append(
                    {
                        "x": float(c.get("x", 0.0)),
                        "y": float(c.get("y", 0.0)),
                        "z": float(c.get("z", 0.0)),
                    }
                )
            else:
                coord_list.append(
                    {
                        "x": float(getattr(c, "x", 0.0)),
                        "y": float(getattr(c, "y", 0.0)),
                        "z": float(getattr(c, "z", 0.0)),
                    }
                )
        coords_b64 = base64.b64encode(
            gzip.compress(json.dumps(coord_list, separators=(",", ":")).encode("utf-8"))
        ).decode("ascii")

        clean_profile = (led_profile or "RGB").upper()
        if clean_profile not in ("RGB", "RGBW"):
            clean_profile = "RGB"
        clean_type = (cloud_type or "MEDIA").upper()
        twinkly_fit = _CLOUD_FIT_MODE_MAP.get((fit_mode or "cover").lower(), "CROP")

        filters: list[dict[str, Any]] = []
        if clean_type == "MEDIA" and geometry == "cone":
            filters.append({"name": "cylindricLayout"})
        filters.append({"name": "gammaCorrection", "params": {"value": 1}})

        params: dict[str, Any] = {"filters": filters}
        if clean_type == "MEDIA":
            params["mode"] = twinkly_fit

        layout_obj: dict[str, Any] = {
            "aspectXY": "1",
            "aspectXZ": "1",
            "source": (layout_source or "2d").lower(),
            "coords": coords_b64,
        }
        if geometry is not None:
            layout_obj["geometry"] = geometry

        payload: dict[str, Any] = {
            "sourceUUID": source_uuid,
            "ledProfile": clean_profile,
            "fps": max(1, min(60, int(fps))),
            "capacity": int(capacity),
            "layout": layout_obj,
            "params": params,
        }

        expanded_from_rgb = False
        effective_profile = clean_profile
        async with session.post(
            f"{origin}/v3/effects/build/inline",
            json=payload,
            headers={**headers, "Content-Type": "application/json"},
            timeout=aiohttp.ClientTimeout(total=30.0, connect=5.0, sock_read=25.0),
        ) as resp:
            if resp.status == 400 and clean_profile == "RGBW":
                # Some legacy/store effects only support RGB; retry with RGB and expand to [W,R,G,B]
                retry_payload = {**payload, "ledProfile": "RGB"}
                async with session.post(
                    f"{origin}/v3/effects/build/inline",
                    json=retry_payload,
                    headers={**headers, "Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=30.0, connect=5.0, sock_read=25.0),
                ) as retry_resp:
                    if retry_resp.status in (401, 403):
                        raise TwinklyCloudAuthError(
                            f"Cloud build unauthorized (HTTP {retry_resp.status}); please sign in again"
                        )
                    if retry_resp.status not in (200, 201, 202):
                        err_txt = (await retry_resp.text())[:240]
                        raise RuntimeError(
                            f"Cloud build start failed (HTTP {retry_resp.status}): {err_txt}"
                        )
                    start_data = await retry_resp.json(content_type=None)
                    effective_profile = "RGB"
                    expanded_from_rgb = True
            elif resp.status in (401, 403):
                raise TwinklyCloudAuthError(
                    f"Cloud build unauthorized (HTTP {resp.status}); please sign in again"
                )
            elif resp.status not in (200, 201, 202):
                err_txt = (await resp.text())[:240]
                raise RuntimeError(
                    f"Cloud build start failed (HTTP {resp.status}): {err_txt}"
                )
            else:
                start_data = await resp.json(content_type=None)

        compiled = start_data.get("compiledEffect") if isinstance(start_data, dict) else None
        build_id = str(start_data.get("buildId") or "") if isinstance(start_data, dict) else ""

        started = time.monotonic()
        while not compiled:
            if not build_id:
                raise RuntimeError("Cloud build response missing both compiledEffect and buildId")
            elapsed = time.monotonic() - started
            if elapsed >= timeout_seconds:
                raise RuntimeError(f"Cloud build {build_id} timed out after {int(timeout_seconds)}s")
            await asyncio.sleep(1.0 if elapsed < 10.0 else 2.5)
            async with session.get(
                f"{origin}/v3/effects/build/{build_id}",
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15.0, connect=5.0, sock_read=12.0),
            ) as poll_resp:
                if poll_resp.status in (401, 403):
                    raise TwinklyCloudAuthError(
                        f"Cloud build poll unauthorized (HTTP {poll_resp.status}); please sign in again"
                    )
                if poll_resp.status != 200:
                    raise RuntimeError(f"Cloud build poll failed (HTTP {poll_resp.status})")
                poll_data = await poll_resp.json(content_type=None)
            status = str(poll_data.get("status") or "").upper() if isinstance(poll_data, dict) else ""
            if status == "SUCCEEDED":
                compiled = poll_data.get("compiledEffect")
                if not compiled:
                    raise RuntimeError(f"Cloud build {build_id} succeeded without compiledEffect")
                break
            if status in ("FAILED", "TIMED_OUT", "ERROR"):
                raise RuntimeError(f"Cloud build {build_id} ended with status {status}")

        compiled_id = str(
            compiled.get("id")
            or compiled.get("uuid")
            or compiled.get("compiledId")
            or build_id
        )
        if not compiled_id:
            raise RuntimeError("Compiled effect missing identifier")

        bin_headers = {**headers, "Accept": "application/octet-stream"}
        binary: bytes | None = None
        last_status = 0
        for bin_path in (
            f"/v3/effects/compiled/inline/{compiled_id}/binary",
            f"/v2/effects/compiled/{compiled_id}/binary",
        ):
            async with session.get(
                f"{origin}{bin_path}",
                headers=bin_headers,
                timeout=aiohttp.ClientTimeout(total=45.0, connect=5.0, sock_read=40.0),
            ) as bresp:
                last_status = bresp.status
                if bresp.status == 200:
                    binary = await bresp.read()
                    break
                if bresp.status in (401, 403):
                    raise TwinklyCloudAuthError(
                        f"Compiled binary download unauthorized (HTTP {bresp.status}); please sign in again"
                    )
                if bresp.status != 404:
                    raise RuntimeError(f"Compiled binary download failed (HTTP {bresp.status})")

        if not binary:
            raise RuntimeError(f"Compiled binary unavailable (HTTP {last_status})")

        bpl = 4 if effective_profile == "RGBW" else 3
        frame_size = int(compiled.get("frameSize") or (len(coord_list) * bpl))
        frames_count = int(compiled.get("framesCount") or 0)
        out_fps = int(compiled.get("fps") or fps)
        expected = frames_count * frame_size

        if expected > 0 and len(binary) >= _COMPILED_HEADER_BYTES + expected:
            raw_frames = binary[_COMPILED_HEADER_BYTES : _COMPILED_HEADER_BYTES + expected]
        elif expected > 0 and len(binary) == expected:
            raw_frames = binary
        elif len(binary) > _COMPILED_HEADER_BYTES and frame_size > 0:
            trimmed = binary[_COMPILED_HEADER_BYTES:]
            frames_count = len(trimmed) // frame_size
            raw_frames = trimmed[: frames_count * frame_size]
        else:
            raise RuntimeError(
                f"Invalid compiled binary size ({len(binary)} bytes, frameSize={frame_size}, framesCount={frames_count})"
            )

        if frames_count < 1 or len(raw_frames) != frames_count * frame_size:
            raise RuntimeError(
                f"Compiled frame mismatch: frames={frames_count}, bytes={len(raw_frames)}, frameSize={frame_size}"
            )

        if expanded_from_rgb:
            # Expand 3-byte RGB triplets to 4-byte Twinkly RGBW wire order [W=0, R, G, B]
            wrgb = bytearray((len(raw_frames) // 3) * 4)
            j = 0
            for i in range(0, len(raw_frames), 3):
                wrgb[j] = 0
                wrgb[j + 1] = raw_frames[i]
                wrgb[j + 2] = raw_frames[i + 1]
                wrgb[j + 3] = raw_frames[i + 2]
                j += 4
            raw_frames = bytes(wrgb)

        return raw_frames, frames_count, max(1, out_fps), compiled_id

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


def make_virtual_2d_square_coords(grid_size: int = 32) -> list[LedCoordinate]:
    """Generate a virtual `grid_size x grid_size` 2D square coordinate grid (top-to-bottom row-major)."""
    n = max(2, min(64, int(grid_size)))
    denom = float(n - 1)
    coords: list[LedCoordinate] = []
    for row in range(n):
        y = 1.0 - (2.0 * row) / denom
        for col in range(n):
            x = -1.0 + (2.0 * col) / denom
            coords.append(LedCoordinate(x=x, y=y, z=0.0))
    return coords


def _build_fixed_gif_palette() -> tuple[bytes, list[tuple[int, int, int]]]:
    """Build 256-color global palette: 6x6x6 RGB cube (216 colors) + 40 grayscale levels."""
    pal = bytearray()
    entries: list[tuple[int, int, int]] = []
    levels = (0, 51, 102, 153, 204, 255)
    for r in levels:
        for g in levels:
            for b in levels:
                pal.extend((r, g, b))
                entries.append((r, g, b))
    for k in range(40):
        v = round((k * 255) / 39)
        pal.extend((v, v, v))
        entries.append((v, v, v))
    return bytes(pal), entries


def _quantize_rgb_to_fixed_palette(raw_rgb: bytes, w: int, h: int, upscale_factor: int) -> bytes:
    """Quantize one RGB frame to 256-color fixed palette with optional integer nearest upscale."""
    out_w = w * upscale_factor
    indices = bytearray(out_w * h * upscale_factor)
    levels = (0, 51, 102, 153, 204, 255)
    row_stride = w * 3
    for y in range(h):
        src_row = y * row_stride
        row_q = bytearray(out_w)
        for x in range(w):
            off = src_row + x * 3
            r = raw_rgb[off]
            g = raw_rgb[off + 1]
            b = raw_rgb[off + 2]
            ri = (r + 25) // 51
            gi = (g + 25) // 51
            bi = (b + 25) // 51
            if ri > 5:
                ri = 5
            if gi > 5:
                gi = 5
            if bi > 5:
                bi = 5
            cube_idx = ri * 36 + gi * 6 + bi
            dr = r - levels[ri]
            dg = g - levels[gi]
            db = b - levels[bi]
            cube_err = dr * dr + dg * dg + db * db
            if max(r, g, b) - min(r, g, b) <= 18:
                lum = (r * 77 + g * 150 + b * 29) >> 8
                gk = (lum * 39 + 127) // 255
                if gk > 39:
                    gk = 39
                gv = round((gk * 255) / 39)
                gr = r - gv
                gg = g - gv
                gb = b - gv
                gray_err = gr * gr + gg * gg + gb * gb
                idx = 216 + gk if gray_err < cube_err else cube_idx
            else:
                idx = cube_idx
            if upscale_factor == 1:
                row_q[x] = idx
            else:
                dst_x = x * upscale_factor
                for u in range(upscale_factor):
                    row_q[dst_x + u] = idx
        base_y = y * upscale_factor
        for v in range(upscale_factor):
            start = (base_y + v) * out_w
            indices[start : start + out_w] = row_q
    return bytes(indices)


def _lzw_encode_gif_blocks(indices: bytes, min_code_size: int = 8) -> bytes:
    """LSB-first LZW encoder returning GIF image data bytes (min_code_size + sub-blocks + terminator)."""
    clear_code = 1 << min_code_size
    eoi_code = clear_code + 1
    code_size = min_code_size + 1
    next_code = eoi_code + 1
    max_table = 4096
    table: dict[int, int] = {}

    bit_buf = 0
    bit_count = 0
    out = bytearray()

    def _emit(code: int) -> None:
        nonlocal bit_buf, bit_count
        bit_buf |= code << bit_count
        bit_count += code_size
        while bit_count >= 8:
            out.append(bit_buf & 0xFF)
            bit_buf >>= 8
            bit_count -= 8

    _emit(clear_code)
    if indices:
        prefix = indices[0]
        for ch in indices[1:]:
            key = (prefix << 8) | ch
            found = table.get(key)
            if found is not None:
                prefix = found
            else:
                _emit(prefix)
                if next_code < max_table:
                    table[key] = next_code
                    next_code += 1
                    if next_code > (1 << code_size) and code_size < 12:
                        code_size += 1
                else:
                    _emit(clear_code)
                    table.clear()
                    code_size = min_code_size + 1
                    next_code = eoi_code + 1
                prefix = ch
        _emit(prefix)
    _emit(eoi_code)
    if bit_count > 0:
        out.append(bit_buf & 0xFF)

    blocks = bytearray((min_code_size,))
    total = len(out)
    pos = 0
    while pos < total:
        end = min(total, pos + 255)
        blocks.append(end - pos)
        blocks.extend(out[pos:end])
        pos = end
    blocks.append(0)
    return bytes(blocks)


def encode_rgb_frames_to_gif(
    raw_rgb: bytes,
    width: int,
    height: int,
    frames_count: int,
    fps: int = 15,
    upscale_to: int = 96,
) -> bytes:
    """Encode raw packed RGB frames to an animated GIF89a (uses Pillow when available, stdlib LZW fallback)."""
    w = max(1, int(width))
    h = max(1, int(height))
    fc = max(1, int(frames_count))
    frame_bytes = w * h * 3
    if len(raw_rgb) < fc * frame_bytes:
        fc = len(raw_rgb) // frame_bytes
    if fc < 1:
        raise ValueError("Insufficient RGB frame data to encode GIF")

    delay_ms = max(20, round(1000 / max(1, int(fps))))
    delay_cs = max(2, round(delay_ms / 10))
    target_w = int(upscale_to) if upscale_to and upscale_to > w else w
    target_h = int(upscale_to) if upscale_to and upscale_to > h else h

    try:
        from io import BytesIO
        from PIL import Image  # type: ignore[import-not-found]

        pil_frames = []
        for fi in range(fc):
            chunk = raw_rgb[fi * frame_bytes : (fi + 1) * frame_bytes]
            img = Image.frombytes("RGB", (w, h), chunk)
            if target_w != w or target_h != h:
                img = img.resize((target_w, target_h), Image.Resampling.BILINEAR)
            pil_frames.append(img.convert("P", palette=Image.Palette.ADAPTIVE, colors=256))
        buf = BytesIO()
        pil_frames[0].save(
            buf,
            format="GIF",
            save_all=True,
            append_images=pil_frames[1:],
            duration=delay_ms,
            loop=0,
            optimize=True,
        )
        return buf.getvalue()
    except ImportError:
        pass

    # Pure-Python GIF89a fallback (zero external dependencies)
    upscale_factor = max(1, target_w // w) if w == h else 1
    out_w = w * upscale_factor
    out_h = h * upscale_factor
    palette_bytes, _ = _build_fixed_gif_palette()

    gif = bytearray()
    gif.extend(b"GIF89a")
    # Logical Screen Descriptor: GCT flag=1, color res=7 (8-bit), sort=0, size=7 (256 colors)
    gif.extend(struct.pack("<HHBBB", out_w, out_h, 0xF7, 0, 0))
    gif.extend(palette_bytes)
    # NETSCAPE2.0 looping application extension (infinite loop)
    if fc > 1:
        gif.extend(b"\x21\xFF\x0BNETSCAPE2.0\x03\x01\x00\x00\x00")

    for fi in range(fc):
        chunk = raw_rgb[fi * frame_bytes : (fi + 1) * frame_bytes]
        indices = _quantize_rgb_to_fixed_palette(chunk, w, h, upscale_factor)
        # Graphic Control Extension: disposal=1 (do not dispose), no transparency
        gif.extend(struct.pack("<BBBBHBB", 0x21, 0xF9, 0x04, 0x04, delay_cs, 0, 0))
        # Image Descriptor
        gif.extend(struct.pack("<BHHHHB", 0x2C, 0, 0, out_w, out_h, 0))
        gif.extend(_lzw_encode_gif_blocks(indices, 8))

    gif.append(0x3B)
    return bytes(gif)
