"""Constants for the Twinkly Pro integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "twinkly_pro"
NAME: Final = "Twinkly Pro"
VERSION: Final = "0.10.1"

# Configuration keys
CONF_DEVICES: Final = "devices"
CONF_HOST: Final = "host"
CONF_MAC: Final = "mac"
CONF_DEVICE_NAME: Final = "device_name"
CONF_PRODUCT_CODE: Final = "product_code"
CONF_HW_ID: Final = "hw_id"
CONF_LED_PROFILE: Final = "led_profile"
CONF_NUM_LEDS: Final = "number_of_led"
CONF_CLOUD_EMAIL: Final = "cloud_email"
CONF_CLOUD_PASSWORD: Final = "cloud_password"
CONF_SKIP_CLOUD: Final = "skip_cloud"
CONF_SELECTED_DEVICES: Final = "selected_devices"
CONF_SELECTED_CLOUD_DEVICES: Final = "selected_cloud_devices"
CONF_SELECTED_LAN_DEVICES: Final = "selected_lan_devices"
CONF_ADD_MANUAL_IP: Final = "add_manual_ip"
CONF_SKIP_MANUAL: Final = "skip_manual"
CONF_SCENE_NAME: Final = "scene_name"
CONF_COMPOSITION_NAME: Final = "composition_name"
CONF_GROUP_UID: Final = "group_uid"
CONF_ENABLE_PANEL: Final = "enable_panel"

# Default values
DEFAULT_PORT: Final = 80
UDP_RT_PORT: Final = 7777
DEFAULT_SCAN_INTERVAL: Final = 10  # seconds

# Twinkly operating modes
MODE_OFF: Final = "off"
MODE_COLOR: Final = "color"
MODE_DEMO: Final = "demo"
MODE_MOVIE: Final = "movie"
MODE_PLAYLIST: Final = "playlist"
MODE_MUSIC: Final = "music"
MODE_RT: Final = "rt"
MODE_EFFECT: Final = "effect"

ALL_MODES: Final[list[str]] = [
    MODE_OFF,
    MODE_COLOR,
    MODE_MOVIE,
    MODE_PLAYLIST,
    MODE_MUSIC,
    MODE_RT,
    MODE_DEMO,
]

# Group sync roles
SYNC_MODE_NONE: Final = "none"
SYNC_MODE_MASTER: Final = "master"
SYNC_MODE_SLAVE: Final = "slave"

# LED Profiles
LED_PROFILE_RGB: Final = "RGB"
LED_PROFILE_RGBW: Final = "RGBW"
LED_PROFILE_AWW: Final = "AWW"

# Aspect / fit mapping modes (3 variants for every effect on any layout)
FIT_MODE_COVER: Final = "cover"
FIT_MODE_CONTAIN: Final = "contain"
FIT_MODE_STRETCH: Final = "stretch"
VALID_FIT_MODES: Final[tuple[str, ...]] = (
    FIT_MODE_COVER,
    FIT_MODE_CONTAIN,
    FIT_MODE_STRETCH,
)

# Built-in procedural effects for generator, gallery & RT streaming (36 total: 28 visual + 8 music)
EFFECT_RAINBOW_WAVE: Final = "rainbow_wave"
EFFECT_GRADIENT_FLOW: Final = "gradient_flow"
EFFECT_PLASMA_2D: Final = "plasma_2d"
EFFECT_SPARKLE_TWINKLE: Final = "sparkle_twinkle"
EFFECT_FIRE_FLAME: Final = "fire_flame"
EFFECT_EQUALIZER_BARS: Final = "equalizer_bars"
EFFECT_MATRIX_RAIN: Final = "matrix_rain"
EFFECT_AURORA_BOREALIS: Final = "aurora_borealis"

BUILTIN_EFFECT_PRESETS: Final[dict[str, str]] = {
    # Original 8 presets (kept unchanged for full backward compatibility)
    EFFECT_RAINBOW_WAVE: "Rainbow Wave (2D/3D)",
    EFFECT_GRADIENT_FLOW: "Gradient Flow",
    EFFECT_PLASMA_2D: "Cyber Plasma",
    EFFECT_SPARKLE_TWINKLE: "Starlight Sparkle",
    EFFECT_FIRE_FLAME: "Warm Fireplace",
    EFFECT_EQUALIZER_BARS: "Audio Equalizer Bars",
    EFFECT_MATRIX_RAIN: "Emerald Matrix Rain",
    EFFECT_AURORA_BOREALIS: "Aurora Borealis",
    # 21 Visual / Gallery / Pack presets
    "snow": "Falling Snow",
    "snake": "Neon Snake Stripes",
    "bright_twinkle": "Bright Twinkle",
    "candy_cane": "Candy Cane Stripes",
    "diagonal_stripes": "Diagonal Barber Stripes",
    "frozen_ice": "Frozen Ice Crystals",
    "glacier_waves": "Glacier Waves",
    "christmas_tree": "Christmas Tree Glow",
    "advent_candles": "Advent Candles",
    "fireworks": "New Year Fireworks",
    "confetti_party": "Confetti Party",
    "halloween_pumpkin": "Halloween Pumpkin",
    "ghost_wisp": "Ghost Wisp",
    "ocean_caustics": "Ocean Caustics",
    "lava_lamp": "Lava Lamp",
    "neon_grid": "Cyber Neon Grid",
    "pixel_heart": "Pixel Art Heart",
    "pixel_arcade": "Pixel Arcade Invader",
    "helix_3d": "3D Double Helix",
    "vortex_3d": "3D Color Vortex",
    "anniversary_gold": "10Years Gold Spark",
    # 7 Additional 3rd-party Music / Audio-Reactive presets (LedFx & xled_plus inspired)
    "music_bpm_pulse": "Music: BPM Hue Pulse",
    "music_vu_center": "Music: Center VU Meter",
    "music_frequency_waves": "Music: Frequency Waves",
    "music_bass_ripples": "Music: Bass Ripples",
    "music_psychedelica": "Music: Psychedelica",
    "music_red_vertigo": "Music: Red Vertigo",
    "music_dancing_bands": "Music: Dancing Bands",
    # 20 Video-observed Twinkly FX shaders (total: 56 distinct procedural shaders)
    "waves": "Ocean Waves",
    "up_down": "UpDown Flow",
    "horizontal_flag": "Horizontal Flag",
    "vertical_flag": "Vertical Flag",
    "eclipse": "Solar Eclipse",
    "tartan": "Scottish Tartan",
    "pulse": "Soft Pulse",
    "shooting_star": "Shooting Star",
    "sliding_doors": "Sliding Doors",
    "twister": "Color Twister",
    "heart_mirror": "Heart Mirror",
    "lightnings": "Storm Lightnings",
    "kaleido_spin": "Kaleido Spin",
    "comet": "Comet Trail",
    "pinwheel": "Rainbow Pinwheel",
    "cyclone": "Neon Cyclone",
    "hypnosis": "Hypnosis Rings",
    "checkered_flag": "Checkered Flag",
    "scanner": "Laser Scanner",
    "fine_sparkles": "Fine Point Sparkles",
    # 8 New Music / Audio-Reactive presets (WLED Sound Reactive & LedFx inspired)
    "music_gravcentric": "Music: Gravcentric (WLED)",
    "music_energy_burst": "Music: Energy Burst (LedFx)",
    "music_scroll_flow": "Music: Scroll Flow (LedFx)",
    "music_wavelength": "Music: Wavelength (LedFx)",
    "music_pitch_spectrum": "Music: Pitch Spectrum (LedFx)",
    "music_bpm_strobe": "Music: BPM Strobe (LedFx)",
    "music_audio_halo": "Music: Radial Audio Halo",
    "music_waterfall_geq": "Music: 2D GEQ Waterfall (WLED)",
    # 8 New 2D Mapped presets (WLED 2D, Pixelblaze 2D, FastLED inspired)
    "mapped_lissajous": "2D Lissajous Curves (WLED)",
    "mapped_dna_spiral": "2D DNA Double Spiral (WLED)",
    "mapped_metaballs_2d": "2D Liquid Metaballs (Pixelblaze)",
    "mapped_raindrops_2d": "2D Raindrops & Ripples (WLED)",
    "mapped_sun_radiation": "2D Sun Radiation (WLED)",
    "mapped_julia_fractal": "2D Julia Fractal Flow",
    "mapped_bouncing_balls": "2D Gravity Bouncing Balls (FastLED)",
    "mapped_twinklefox": "TwinkleFOX Pride (FastLED)",
    # 8 New True 3D Volumetric presets (standupmaths/xmastree, Pixelblaze 3D SDF)
    "vol3d_rotating_plane": "3D Rotating Plane Sweep (XmasTree)",
    "vol3d_expanding_spheres": "3D Expanding Spheres (3D SDF)",
    "vol3d_barber_pole": "3D Volumetric Barber Pole",
    "vol3d_beacon_lighthouse": "3D Lighthouse Beacon",
    "vol3d_gyro_rings": "3D Gyroscope Rings (Pixelblaze 3D)",
    "vol3d_cube_wireframe": "3D Rotating Cube & Octants",
    "vol3d_volumetric_fireworks": "3D Volumetric Fireworks",
    "vol3d_starfield_warp": "3D Starfield Warp",
}

MUSIC_PRESET_KEYS: Final[tuple[str, ...]] = (
    EFFECT_EQUALIZER_BARS,
    "music_bpm_pulse",
    "music_vu_center",
    "music_frequency_waves",
    "music_bass_ripples",
    "music_psychedelica",
    "music_red_vertigo",
    "music_dancing_bands",
    "music_gravcentric",
    "music_energy_burst",
    "music_scroll_flow",
    "music_wavelength",
    "music_pitch_spectrum",
    "music_bpm_strobe",
    "music_audio_halo",
    "music_waterfall_geq",
)

# Services
SERVICE_SET_MODE: Final = "set_mode"
SERVICE_UPLOAD_GENERATED_MOVIE: Final = "upload_generated_movie"
SERVICE_SET_PLAYLIST: Final = "set_playlist"
SERVICE_START_RT_EFFECT: Final = "start_rt_effect"
SERVICE_STOP_RT_EFFECT: Final = "stop_rt_effect"
SERVICE_CONFIGURE_SYNC_GROUP: Final = "configure_sync_group"
SERVICE_APPLY_SCENE: Final = "apply_scene"
SERVICE_DELETE_ALL_EFFECTS: Final = "delete_all_effects"
SERVICE_SYNC_CLOUD_CATALOG: Final = "sync_cloud_catalog"

# Panel configuration
PANEL_URL_PATH: Final = "twinkly-pro"
PANEL_TITLE: Final = "Twinkly Studio"
PANEL_ICON: Final = "mdi:string-lights"
PANEL_STATIC_PATH: Final = "/twinkly_pro_static"
