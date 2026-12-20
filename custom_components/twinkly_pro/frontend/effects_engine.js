/**
 * Twinkly Studio Pro v0.10.0 — Adaptive-Resolution HD Effect Shader Engine (80 Shaders)
 * Mirrors Python twinkly_client/movie_encoder.py with 3 mobile-app render styles:
 *   - "hd_shader": silky-smooth high-res ImageData (88x88 tiles / 160x160 preview)
 *   - "pixel_matrix": crisp glowing LED matrix squares (88x88 tiles / 160x160 preview)
 *   - "fine_particles": ultra-fine pinpoint sparkles on deep night background (88x88 tiles / 160x160 preview)
 */

export const FIT_MODE_LABELS = {
  cover: "Заполнение (на всю гирлянду)",
  contain: "Исходный (с полями)",
  stretch: "Растянуть (по ширине и высоте)",
};

export const FIT_MODE_SHORT = {
  cover: "Заполнить",
  contain: "Исходный",
  stretch: "Растянуть",
};

export const EFFECT_RENDER_STYLES = ["hd_shader", "pixel_matrix", "fine_particles"];

export const PIXEL_ART_PRESETS = new Set([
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
  "music_waterfall_geq",
  "mapped_bouncing_balls",
]);

export const FINE_PARTICLE_PRESETS = new Set([
  "fine_sparkles",
  "snow",
  "bright_twinkle",
  "sparkle_twinkle",
  "shooting_star",
  "confetti_party",
]);

export function isPixelArtPreset(preset) {
  return PIXEL_ART_PRESETS.has(String(preset || ""));
}

export function resolveRenderStyle(preset, explicitStyle = "") {
  if (explicitStyle && EFFECT_RENDER_STYLES.includes(explicitStyle)) return explicitStyle;
  if (PIXEL_ART_PRESETS.has(preset)) return "pixel_matrix";
  if (FINE_PARTICLE_PRESETS.has(preset)) return "fine_particles";
  return "hd_shader";
}

const HEART_BITMAP = [
  "00000000", "01100110", "11111111", "11211111",
  "11111111", "01111110", "00111100", "00011000",
];
const ARCADE_BITMAP = [
  "00100100", "00011000", "01111110", "11211211",
  "11111111", "10111101", "10100101", "00011000",
];
const PUMPKIN_BITMAP = [
  "00022000", "00020000", "01111110", "11211211",
  "11111111", "12122121", "01111110", "00111100",
];

export function hexToRgb(hex, fallback = [255, 0, 127]) {
  const clean = String(hex || "").replace("#", "").trim();
  if (clean.length === 6) {
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    if (Number.isFinite(r) && Number.isFinite(g) && Number.isFinite(b)) return [r, g, b];
  }
  return fallback;
}

export function hsvToRgb(h, s, v) {
  h = ((h % 1) + 1) % 1;
  s = Math.max(0, Math.min(1, s));
  v = Math.max(0, Math.min(1, v));
  const i = Math.floor(h * 6);
  const f = h * 6 - i;
  const p = v * (1 - s);
  const q = v * (1 - f * s);
  const t = v * (1 - (1 - f) * s);
  let r = 0, g = 0, b = 0;
  switch (i % 6) {
    case 0: r = v; g = t; b = p; break;
    case 1: r = q; g = v; b = p; break;
    case 2: r = p; g = v; b = t; break;
    case 3: r = p; g = q; b = v; break;
    case 4: r = t; g = p; b = v; break;
    case 5: r = v; g = p; b = q; break;
  }
  return [Math.round(r * 255), Math.round(g * 255), Math.round(b * 255)];
}

function lerp(a, b, u) {
  const t = Math.max(0, Math.min(1, u));
  return [
    Math.round(a[0] + (b[0] - a[0]) * t),
    Math.round(a[1] + (b[1] - a[1]) * t),
    Math.round(a[2] + (b[2] - a[2]) * t),
  ];
}

function sampleBitmap(bmp, nx, ny) {
  const gx = Math.max(0, Math.min(7, Math.floor(nx * 8)));
  const gy = Math.max(0, Math.min(7, Math.floor((1 - ny) * 8)));
  return Number(bmp[gy][gx]) || 0;
}

export function mapNormalizedCoords(rawCoords, fitMode = "stretch") {
  if (!rawCoords || !rawCoords.length) return [];
  let minX = Infinity, maxX = -Infinity;
  let minY = Infinity, maxY = -Infinity;
  let minZ = Infinity, maxZ = -Infinity;
  for (const c of rawCoords) {
    if (c.x < minX) minX = c.x;
    if (c.x > maxX) maxX = c.x;
    if (c.y < minY) minY = c.y;
    if (c.y > maxY) maxY = c.y;
    if (c.z < minZ) minZ = c.z;
    if (c.z > maxZ) maxZ = c.z;
  }
  const spanX = maxX - minX;
  const spanY = maxY - minY;
  const spanZ = maxZ - minZ || 1;
  const midX = (minX + maxX) * 0.5;
  const midY = (minY + maxY) * 0.5;

  if (fitMode === "cover") {
    const s = Math.max(spanX, spanY) || 1;
    return rawCoords.map((c) => ({
      u: 0.5 + (c.x - midX) / s,
      v: 0.5 + (c.y - midY) / s,
      w: (c.z - minZ) / spanZ,
      inBounds: true,
    }));
  }
  if (fitMode === "contain") {
    const s = spanX > 1e-6 && spanY > 1e-6 ? Math.min(spanX, spanY) : Math.max(spanX, spanY) || 1;
    return rawCoords.map((c) => {
      const u = 0.5 + (c.x - midX) / s;
      const v = 0.5 + (c.y - midY) / s;
      return { u, v, w: (c.z - minZ) / spanZ, inBounds: u >= 0 && u <= 1 && v >= 0 && v <= 1 };
    });
  }
  const sx = spanX || 1;
  const sy = spanY || 1;
  return rawCoords.map((c) => ({
    u: (c.x - minX) / sx,
    v: (c.y - minY) / sy,
    w: (c.z - minZ) / spanZ,
    inBounds: true,
  }));
}

export function computeEffectColor(preset, idx, nx, ny, nz, inBounds, phase, params = {}) {
  if (!inBounds) return [10, 12, 22];

  const speed = Number(params.speed) || 1.0;
  const scale = Number(params.scale) || 1.0;
  const t = phase * speed;
  const tau = Math.PI * 2;
  const c1 = hexToRgb(params.primary_color || "#ff007f");
  const c2 = hexToRgb(params.secondary_color || "#00e5ff");
  const c3 = hexToRgb(params.tertiary_color || "#7c00ff");

  switch (preset) {
    case "rainbow_wave":
      return hsvToRgb(nx * 0.6 * scale + ny * 0.8 * scale + nz * 0.3 - t, 0.92, 1.0);
    case "gradient_flow": {
      const w = 0.5 + 0.5 * Math.sin((ny * 3.5 * scale + nx * 1.5 * scale - t) * tau);
      return w < 0.5 ? lerp(c1, c2, w * 2) : lerp(c2, c3, (w - 0.5) * 2);
    }
    case "plasma_2d": {
      const v1 = Math.sin((nx * 4 * scale + t) * tau);
      const v2 = Math.sin((ny * 4 * scale - t * 0.8) * tau);
      const v3 = Math.sin(((nx + ny + nz) * 2.5 * scale + t * 0.5) * tau);
      const p = (v1 + v2 + v3) / 6 + 0.5;
      return hsvToRgb(p * 0.75 + t * 0.2, 0.9, 1.0);
    }
    case "sparkle_twinkle": {
      const seed = ((idx * 2654435761) >>> 0) / 0xffffffff;
      const lw = Math.sin((t * 1.5 + seed) * tau);
      const sp = Math.max(0, (lw - 0.72) / 0.28);
      const base = lerp(c1, [255, 255, 255], sp);
      const f = 0.22 + 0.78 * sp;
      return [Math.round(base[0] * f), Math.round(base[1] * f), Math.round(base[2] * f)];
    }
    case "fire_flame": {
      const flick = 0.5 + 0.5 * Math.sin((nx * 6 + ny * 3 - t * 3 + (idx % 7) * 0.4) * tau);
      const heat = Math.max(0, Math.min(1, 1 - ny * 0.85 + (flick - 0.5) * 0.35));
      return hsvToRgb(heat * 0.12, 1 - Math.max(0, (heat - 0.85) * 3), Math.min(1, heat * 1.25));
    }
    case "equalizer_bars": {
      const band = Math.floor(nx * 7.99);
      const freq = 1 + (band % 4) * 0.5;
      const barH = 0.2 + 0.75 * (0.5 + 0.5 * Math.sin((t * freq + band * 0.37) * tau));
      if (ny <= barH) return hsvToRgb(0.45 - ny * 0.45, 0.95, 1.0);
      if (Math.abs(ny - barH) < 0.06) return [255, 255, 255];
      return [12, 14, 28];
    }
    case "matrix_rain": {
      const col = Math.floor(nx * 12);
      const offset = ((col * 1597334677) & 0xffff) / 0xffff;
      const dropY = 1 - ((t * 1.2 + offset) % 1);
      const dist = (((ny - dropY) % 1) + 1) % 1;
      if (dist < 0.28) {
        const inten = 1 - dist / 0.28;
        return dist < 0.04 ? [190, 255, 190] : [Math.round(c1[0] * inten * 0.2), Math.round(Math.max(180, c1[1]) * inten), Math.round(c1[2] * inten * 0.3)];
      }
      return [4, 18, 8];
    }
    case "aurora_borealis": {
      const curtain = Math.sin((nx * 2.5 * scale + nz * 1.5 + t * 0.7) * tau);
      const center = 0.5 + 0.25 * curtain;
      const glow = Math.max(0.08, 1 - Math.abs(ny - center) * 2.5);
      return hsvToRgb(0.38 + ny * 0.28 + 0.08 * curtain, 0.88, glow);
    }
    case "snow": {
      const col = Math.floor(nx * 14 * scale);
      const seed = (((col * 73856093) ^ (Math.floor(ny * 20) * 19349663)) & 0xffff) / 0xffff;
      const fallY = 1 - ((t * (0.55 + (col % 3) * 0.15) + col * 0.19) % 1);
      const dist = Math.abs((((ny - fallY + 0.5) % 1) + 1) % 1 - 0.5);
      const tw = 0.5 + 0.5 * Math.sin((t * 1.8 + seed * 6) * tau);
      if (dist < 0.085 && tw > 0.32) {
        const bv = Math.max(0, 1 - dist / 0.085);
        return [Math.round(230 * bv), Math.round(240 * bv), Math.round(255 * bv)];
      }
      return [6, 12, 28];
    }
    case "snake": {
      const row = Math.floor(ny * 10 * scale);
      const dir = row % 2 === 0 ? 1 : -1;
      const pos = (((nx * 1.4 - dir * t * 1.1 + row * 0.13) % 1) + 1) % 1;
      if (pos < 0.42) {
        const inten = 1 - pos / 0.42;
        const c = row % 2 === 0 ? c2 : c1;
        return [Math.round(c[0] * inten), Math.round(c[1] * inten), Math.round(c[2] * inten)];
      }
      return [8, 8, 16];
    }
    case "bright_twinkle": {
      const seed = ((idx * 2246822519) >>> 0) / 0xffffffff;
      const pulse = Math.pow(Math.max(0, Math.sin((t * 2.2 + seed * 5) * tau)), 4);
      const col = idx % 3 === 0 ? c1 : idx % 3 === 1 ? [255, 250, 230] : c2;
      return lerp([10, 10, 18], col, pulse);
    }
    case "candy_cane": {
      const stripe = (((nx * 3 * scale + ny * 3 * scale - t * 0.9) % 1) + 1) % 1;
      if (stripe < 0.45) return [235, 20, 30];
      if (stripe < 0.5 || stripe > 0.95) return [190, 160, 160];
      return [255, 245, 240];
    }
    case "diagonal_stripes": {
      const pos = ((((nx + ny) * 3.5 * scale - t * 0.8) % 1) + 1) % 1;
      return pos < 0.33 ? c1 : pos < 0.66 ? c2 : c3;
    }
    case "frozen_ice": {
      const w1 = 0.5 + 0.5 * Math.sin((nx * 3 * scale + ny * 2 + t * 0.5) * tau);
      const w2 = 0.5 + 0.5 * Math.cos((nx * 2 - ny * 4 * scale - t * 0.7) * tau);
      const sh = ((idx * 1597334677) & 0xffff) / 0xffff;
      const sp = Math.max(0, Math.sin((t * 1.4 + sh * 8) * tau) - 0.75) * 4;
      const base = lerp([8, 35, 110], [70, 210, 255], (w1 + w2) * 0.5);
      return lerp(base, [255, 255, 255], sp);
    }
    case "glacier_waves": {
      const w = 0.5 + 0.5 * Math.sin((ny * 2.8 * scale + 0.4 * Math.sin(nx * 5 + t) - t * 0.6) * tau);
      return w < 0.5 ? lerp([5, 22, 65], [0, 145, 220], w * 2) : lerp([0, 145, 220], [200, 248, 255], (w - 0.5) * 2);
    }
    case "christmas_tree": {
      const seed = ((idx * 2654435761) & 0xffff) / 0xffff;
      if (ny > 0.9) return [255, 215, 70];
      if (seed > 0.8) {
        const tw = 0.4 + 0.6 * (0.5 + 0.5 * Math.sin((t * 1.6 + seed * 10) * tau));
        const c = [[255, 30, 30], [255, 200, 30], [50, 150, 255]][idx % 3];
        return [Math.round(c[0] * tw), Math.round(c[1] * tw), Math.round(c[2] * tw)];
      }
      const shade = 0.45 + 0.55 * (1 - ny * 0.4);
      return [Math.round(10 * shade), Math.round(150 * shade), Math.round(35 * shade)];
    }
    case "advent_candles": {
      const candles = [0.15, 0.38, 0.62, 0.85];
      let best = 0;
      candles.forEach((cx, ci) => {
        const sway = 0.02 * Math.sin((t * 2.5 + ci * 0.9) * tau);
        const dx = Math.abs(nx - (cx + sway));
        const flick = 0.5 + 0.5 * Math.sin((t * 4 + ci * 1.7) * tau);
        if (ny < 0.55 && dx < 0.07) best = Math.max(best, 0.45);
        else if (ny >= 0.55 && ny <= 0.88) {
          const dy = (ny - 0.68) / (0.14 + flick * 0.05);
          best = Math.max(best, Math.max(0, 1 - Math.hypot(dx / 0.055, dy)));
        }
      });
      if (best > 0.7) return [255, 235, 160];
      if (best > 0.3) return [255, Math.round(145 * best), 20];
      return [18, 6, 4];
    }
    case "fireworks": {
      let br = 0, bg = 0, bb = 0;
      for (let bi = 0; bi < 3; bi++) {
        const lt = ((t * 0.8 + bi * 0.333) % 1 + 1) % 1;
        const cx = 0.2 + bi * 0.3;
        const cy = 0.3 + (0.45 * ((bi * 7 + 3) % 5)) / 4;
        if (lt < 0.25) {
          if (Math.hypot(nx - cx, ny - (lt / 0.25) * cy) < 0.05) br = bg = bb = 255;
        } else {
          const prog = (lt - 0.25) / 0.75;
          const d = Math.abs(Math.hypot(nx - cx, ny - cy) - prog * 0.42);
          if (d < 0.065) {
            const fade = (1 - prog) * (1 - d / 0.065);
            const [r, g, b] = hsvToRgb(bi * 0.31 + t * 0.2, 0.95, fade);
            br = Math.max(br, r); bg = Math.max(bg, g); bb = Math.max(bb, b);
          }
        }
      }
      return [br, bg, bb];
    }
    case "confetti_party": {
      const seed = ((idx * 2654435761) & 0xffff) / 0xffff;
      const pop = Math.max(0, Math.sin((t * 2.4 + seed * 12) * tau));
      return pop > 0.55 ? hsvToRgb(seed * 3 + t * 0.3, 0.92, (pop - 0.55) / 0.45) : [14, 10, 26];
    }
    case "halloween_pumpkin": {
      const v = sampleBitmap(PUMPKIN_BITMAP, nx, ny);
      const flick = 0.75 + 0.25 * Math.sin((t * 3.2 + nx * 2) * tau);
      if (v === 2) return [Math.round(255 * flick), Math.round(220 * flick), 35];
      if (v === 1) return [Math.round(255 * flick), Math.round(90 * flick), 8];
      return [24, 6, 40];
    }
    case "ghost_wisp": {
      const gx = 0.5 + 0.32 * Math.sin(t * tau);
      const gy = 0.5 + 0.25 * Math.sin(t * 2 * tau);
      const g1 = Math.max(0, 1 - Math.hypot(nx - gx, ny - gy) * 3);
      const g2 = Math.max(0, 1 - Math.hypot(nx - (1 - gx), ny - (1 - gy)) * 3.2);
      return lerp([18, 6, 36], [160, 255, 220], Math.max(g1, g2));
    }
    case "ocean_caustics": {
      const v = (Math.sin((nx * 3.5 * scale + t) * tau) + Math.sin((ny * 3.5 * scale - t * 0.7) * tau) + Math.sin(((nx - ny) * 2.5 * scale + t * 0.5) * tau)) / 3;
      return lerp([0, 35, 95], [90, 245, 255], Math.pow(Math.max(0, v), 1.5));
    }
    case "lava_lamp": {
      const b1 = 0.09 / (Math.hypot(nx - (0.35 + 0.2 * Math.sin(t * tau)), ny - (0.5 + 0.35 * Math.cos(t * tau))) + 0.08);
      const b2 = 0.09 / (Math.hypot(nx - (0.65 + 0.2 * Math.cos(t * 0.7 * tau)), ny - (0.5 + 0.35 * Math.sin(t * 0.9 * tau))) + 0.08);
      return lerp(c3, c1, Math.max(0, Math.min(1, (b1 + b2 - 0.9) * 1.4)));
    }
    case "neon_grid": {
      const gx = Math.abs((((nx * 6 * scale + t * 0.4) % 1) + 1) % 1 - 0.5);
      const gy = Math.abs((((ny * 6 * scale - t * 0.6) % 1) + 1) % 1 - 0.5);
      return gx < 0.09 || gy < 0.09 ? lerp(c1, c2, ny) : [10, 6, 26];
    }
    case "pixel_heart": {
      const v = sampleBitmap(HEART_BITMAP, nx, ny);
      const beat = 0.72 + 0.28 * Math.max(0, Math.sin(t * 2 * tau));
      if (v === 2) return [255, 220, 235];
      if (v === 1) return [Math.round(c1[0] * beat), Math.round(c1[1] * beat), Math.round(c1[2] * beat)];
      return [14, 4, 20];
    }
    case "pixel_arcade": {
      const v = sampleBitmap(ARCADE_BITMAP, nx, ny);
      if (v === 2) return [255, 255, 60];
      return v === 1 ? hsvToRgb(t * 0.5 + ny * 0.3, 0.95, 1.0) : [6, 8, 22];
    }
    case "helix_3d": {
      const ang = ny * 3 * scale * tau + t * tau;
      const g1 = Math.max(0, 1 - Math.abs(nx - (0.5 + 0.36 * Math.sin(ang))) * 7);
      const g2 = Math.max(0, 1 - Math.abs(nx - (0.5 + 0.36 * Math.sin(ang + Math.PI))) * 7);
      return [Math.min(255, Math.round(c1[0] * g1 + c2[0] * g2)), Math.min(255, Math.round(c1[1] * g1 + c2[1] * g2)), Math.min(255, Math.round(c1[2] * g1 + c2[2] * g2))];
    }
    case "vortex_3d": {
      const dx = nx - 0.5, dy = ny - 0.5, dist = Math.hypot(dx, dy);
      return hsvToRgb(Math.atan2(dy, dx) / tau + dist * 2.2 * scale - t, 0.95, 0.35 + 0.65 * (0.5 + 0.5 * Math.sin((dist * 6 - t * 2) * tau)));
    }
    case "anniversary_gold": {
      const seed = ((idx * 2654435761) & 0xffff) / 0xffff;
      const sh = 0.5 + 0.5 * Math.sin((t * 1.4 + ny * 2 + seed * 4) * tau);
      const sp = Math.max(0, (sh - 0.82) / 0.18);
      return lerp(lerp([140, 82, 10], [255, 212, 85], sh), [255, 255, 255], sp);
    }

    // Music presets
    case "music_bpm_pulse": {
      const beat = Math.pow(Math.max(0, Math.sin(t * 2 * tau)), 2);
      return hsvToRgb(Math.floor(t * 2) * 0.19 + ny * 0.12, 0.95, 0.18 + 0.82 * beat);
    }
    case "music_vu_center": {
      const amp = 0.18 + 0.78 * (0.5 + 0.5 * Math.sin(t * 2.6 * tau)) * (0.65 + 0.35 * Math.cos(t * 1.1 * tau));
      const dist = Math.abs(nx - 0.5) * 2;
      return dist <= amp ? hsvToRgb(0.35 - dist * 0.35, 0.95, 1.0) : [8, 10, 22];
    }
    case "music_frequency_waves": {
      const w1 = 0.5 + 0.35 * Math.sin((nx * 3 * scale + t * 2) * tau);
      const w2 = 0.5 + 0.25 * Math.sin((nx * 5 * scale - t * 2.8) * tau);
      const d1 = Math.max(0, 1 - Math.abs(ny - w1) * 6.5);
      const d2 = Math.max(0, 1 - Math.abs(ny - w2) * 6.5);
      return [Math.min(255, Math.round(c2[0] * d1 + c1[0] * d2)), Math.min(255, Math.round(c2[1] * d1 + c1[1] * d2)), Math.min(255, Math.round(c2[2] * d1 + c1[2] * d2))];
    }
    case "music_bass_ripples": {
      const dist = Math.hypot(nx - 0.5, ny - 0.5) * 2;
      return hsvToRgb(dist * 0.4 + t * 0.5, 0.94, Math.pow(0.5 + 0.5 * Math.sin((dist * 3.2 * scale - t * 2.4) * tau), 1.8));
    }
    case "music_psychedelica": {
      const v = Math.sin((nx * 5 * scale + t * 1.8) * tau) * Math.cos((ny * 5 * scale - t * 1.4) * tau);
      return hsvToRgb(v * 0.5 + 0.5 + t * 0.7, 1.0, 0.35 + 0.65 * Math.abs(v));
    }
    case "music_red_vertigo": {
      const spin = (nx - 0.5) * Math.cos(t * tau) + (ny - 0.5) * Math.sin(t * tau);
      const st = 0.5 + 0.5 * Math.sin((spin * 10 * scale - t * 2) * tau);
      return st > 0.55 ? [255, 18, 28] : [Math.round(240 * st), Math.round(240 * st), Math.round(245 * st)];
    }
    case "music_dancing_bands": {
      const band = Math.floor(ny * 6);
      const shift = 0.3 * Math.sin((t * (1.2 + band * 0.2) + band * 0.6) * tau);
      return hsvToRgb(band * 0.16 + t * 0.35, 0.92, Math.pow(0.5 + 0.5 * Math.sin(((nx + shift) * 2.5 * scale) * tau), 1.6));
    }

    // 20 Video-observed Twinkly FX shaders
    case "waves": {
      const w1 = 0.5 + 0.22 * Math.sin((nx * 2 * scale + t) * tau);
      const w2 = 0.5 + 0.22 * Math.sin((nx * 3 * scale - t * 1.3 + 0.4) * tau);
      const u = Math.max(0, Math.min(1, (ny - w1 + 0.5) * 0.7 + (ny - w2 + 0.5) * 0.3));
      return u < 0.5 ? lerp(c3, c1, u * 2) : lerp(c1, c2, (u - 0.5) * 2);
    }
    case "up_down": {
      const pos = (((ny + (0.5 + 0.5 * Math.sin(t * tau))) % 1) + 1) % 1;
      return pos < 0.5 ? lerp(c1, c2, pos * 2) : lerp(c2, c3, (pos - 0.5) * 2);
    }
    case "horizontal_flag": {
      const ripple = 0.85 + 0.15 * Math.sin((nx * 3 * scale - t * 1.5) * tau);
      const nyr = Math.max(0, Math.min(0.999, ny + 0.04 * Math.sin((nx * 3 * scale - t * 1.5) * tau)));
      const b = nyr > 0.66 ? c1 : nyr > 0.33 ? c2 : c3;
      return [Math.round(b[0] * ripple), Math.round(b[1] * ripple), Math.round(b[2] * ripple)];
    }
    case "vertical_flag": {
      const ripple = 0.85 + 0.15 * Math.sin((ny * 3 * scale - t * 1.5) * tau);
      const nxr = Math.max(0, Math.min(0.999, nx + 0.04 * Math.sin((ny * 3 * scale - t * 1.5) * tau)));
      const b = nxr < 0.33 ? c1 : nxr < 0.66 ? c2 : c3;
      return [Math.round(b[0] * ripple), Math.round(b[1] * ripple), Math.round(b[2] * ripple)];
    }
    case "eclipse": {
      const dist = Math.hypot(nx - 0.5, ny - 0.5);
      const ringR = 0.28 + 0.05 * Math.sin(t * tau);
      if (dist < ringR - 0.04) return [Math.round(c3[0] * 0.25), Math.round(c3[1] * 0.25), Math.round(c3[2] * 0.25)];
      const corona = Math.max(0, 1 - Math.abs(dist - ringR) * 4.5);
      const flare = 0.75 + 0.25 * Math.sin((Math.atan2(ny - 0.5, nx - 0.5) / tau * 6 + t * 2) * tau);
      const col = lerp(c2, c1, Math.max(0, Math.min(1, (dist - ringR) * 3)));
      const k = corona * flare;
      return [Math.round(col[0] * k), Math.round(col[1] * k), Math.round(col[2] * k)];
    }
    case "tartan": {
      const gx = (((nx * 4 * scale - t * 0.25) % 1) + 1) % 1;
      const gy = (((ny * 4 * scale + t * 0.25) % 1) + 1) % 1;
      const vx = gx < 0.22 ? 1 : gx < 0.5 ? 0.5 : 0;
      const vy = gy < 0.22 ? 1 : gy < 0.5 ? 0.5 : 0;
      if (Math.abs(gx - 0.75) < 0.05 || Math.abs(gy - 0.75) < 0.05) return c3;
      if (vx + vy >= 1.5) return c1;
      if (vx + vy >= 0.8) return lerp(c1, c2, 0.5);
      return [Math.round(c2[0] * 0.45), Math.round(c2[1] * 0.45), Math.round(c2[2] * 0.45)];
    }
    case "pulse": {
      const breath = 0.25 + 0.75 * (0.5 + 0.5 * Math.sin(t * tau));
      const col = lerp(c1, c2, 0.5 + 0.5 * Math.sin((nx + ny + t * 0.5) * tau));
      return [Math.round(col[0] * breath), Math.round(col[1] * breath), Math.round(col[2] * breath)];
    }
    case "shooting_star": {
      let br = 0, bg = 0, bb = 0;
      for (let si = 0; si < 3; si++) {
        const prog = ((t * (0.9 + si * 0.25) + si * 0.37) % 1.4 + 1.4) % 1.4;
        const sx = prog - 0.1, sy = 0.9 - prog * 0.65 - si * 0.18;
        const dx = nx - sx, dy = ny - sy;
        const along = dx * 0.8 - dy * 0.6;
        const perp = Math.abs(dx * 0.6 + dy * 0.8);
        if (along >= -0.35 && along <= 0.05 && perp < 0.045) {
          const k = (1 - Math.max(0, -along) / 0.35) * (1 - perp / 0.045);
          const col = si % 2 === 0 ? c1 : c2;
          br = Math.max(br, Math.round((along > -0.04 ? 255 : col[0]) * k));
          bg = Math.max(bg, Math.round((along > -0.04 ? 255 : col[1]) * k));
          bb = Math.max(bb, Math.round((along > -0.04 ? 255 : col[2]) * k));
        }
      }
      return [Math.min(255, br + 6), Math.min(255, bg + 8), Math.min(255, bb + 20)];
    }
    case "sliding_doors": {
      const openW = 0.45 * (0.5 + 0.5 * Math.sin(t * tau));
      const dc = Math.abs(nx - 0.5);
      if (dc < openW) return lerp(c2, c1, Math.max(0, 1 - dc / Math.max(0.01, openW)));
      if (Math.abs(dc - openW) < 0.045) return [255, 255, 255];
      return [Math.round(c3[0] * 0.35), Math.round(c3[1] * 0.35), Math.round(c3[2] * 0.35)];
    }
    case "twister": {
      const dx = nx - 0.5, dy = ny - 0.5, dist = Math.hypot(dx, dy);
      const band = (((Math.atan2(dy, dx) / tau * 3 + dist * 2.5 * scale - t * 1.4) % 1) + 1) % 1;
      return band < 0.33 ? c1 : band < 0.66 ? c2 : c3;
    }
    case "heart_mirror": {
      const beat = 1 + 0.14 * Math.max(0, Math.sin(t * 2 * tau));
      const xs = ((nx - 0.5) * 2.6) / beat, ys = ((ny - 0.45) * 2.6) / beat;
      const f = Math.pow(xs * xs + ys * ys - 1, 3) - xs * xs * ys * ys * ys;
      if (f <= 0) return lerp(c1, c2, Math.max(0, Math.min(1, 1 + f * 0.8)));
      return lerp(c3, c1, Math.max(0, 1 - f * 1.8) * 0.5);
    }
    case "lightnings": {
      const slot = Math.floor(t * 4);
      const phaseIn = (t * 4) % 1;
      const flash = Math.max(0, 1 - phaseIn * 4);
      const boltX = 0.2 + ((slot * 197) % 60) / 100;
      const d = Math.abs(nx - (boltX + 0.08 * Math.sin((ny * 10 + slot * 1.7) * Math.PI)));
      if (flash > 0.1 && d < 0.04) {
        const k = flash * (1 - d / 0.04);
        return [Math.round(235 * k), Math.round(245 * k), Math.round(255 * k)];
      }
      const sky = 0.15 + 0.45 * flash * Math.max(0, 1 - d * 2);
      return [Math.min(255, Math.round(c3[0] * sky + 12)), Math.min(255, Math.round(c3[1] * sky + 8)), Math.min(255, Math.round(c3[2] * sky + 28))];
    }
    case "kaleido_spin": {
      const dx = nx - 0.5, dy = ny - 0.5, dist = Math.hypot(dx, dy);
      const sector = Math.PI / 3;
      const fold = Math.abs((((Math.atan2(dy, dx) + t * tau) % sector) + sector) % sector - sector * 0.5);
      const v = 0.5 + 0.5 * Math.sin((dist * 6 * scale - t * 2 + fold * 4) * tau);
      return hsvToRgb(fold * 1.2 + dist * 0.8 + t * 0.4, 0.94, 0.25 + 0.75 * v);
    }
    case "comet": {
      const ang = t * tau;
      let best = 0;
      for (let k = 0; k < 10; k++) {
        const ka = ang - k * 0.14;
        const d = Math.hypot(nx - (0.5 + 0.35 * Math.cos(ka)), ny - (0.5 + 0.35 * Math.sin(ka)));
        const r = Math.max(0, 1 - d / (0.14 - k * 0.008)) * (1 - k / 10);
        if (r > best) best = r;
      }
      return lerp(lerp(c3, c1, best), [255, 255, 255], best * best * best);
    }
    case "pinwheel": {
      const blades = (((Math.atan2(ny - 0.5, nx - 0.5) / tau * 6 - t * 1.5) % 1) + 1) % 1;
      return hsvToRgb(Math.floor(blades * 6) / 6 + t * 0.1, 0.94, Math.max(0.15, 0.55 + 0.45 * Math.sin(blades * tau)));
    }
    case "cyclone": {
      const dx = nx - 0.5, dy = ny - 0.5, dist = Math.hypot(dx, dy);
      const arm = 0.5 + 0.5 * Math.sin((Math.atan2(dy, dx) / tau * 2 + dist * 4.5 * scale - t * 2) * tau);
      return hsvToRgb(dist * 0.6 + t * 0.35, 0.95, Math.pow(arm, 1.8) * Math.max(0, 1 - dist * 1.35) + 0.08);
    }
    case "hypnosis": {
      const dist = Math.hypot(nx - 0.5, ny - 0.5) * 2;
      const ring = Math.sin((dist * 5 * scale - t * 2.2) * tau);
      return ring > 0 ? lerp(c1, c2, ring) : [Math.round(c3[0] * 0.2), Math.round(c3[1] * 0.2), Math.round(c3[2] * 0.2)];
    }
    case "checkered_flag": {
      const cx = Math.floor((nx + 0.04 * Math.sin((ny * 3 + t) * tau)) * 6 * scale + t * 0.6);
      const cy = Math.floor((ny + 0.04 * Math.cos((nx * 3 - t) * tau)) * 6 * scale);
      return (cx + cy) % 2 === 0 ? c1 : c2;
    }
    case "scanner": {
      const beam = Math.max(0, 1 - Math.abs(nx - (0.5 + 0.44 * Math.sin(t * 1.5 * tau))) * 5.5);
      return [Math.min(255, Math.round(c1[0] * beam + c3[0] * 0.25)), Math.min(255, Math.round(c1[1] * beam + c3[1] * 0.25)), Math.min(255, Math.round(c1[2] * beam + c3[2] * 0.25))];
    }
    case "fine_sparkles": {
      const seedA = ((idx * 2654435761) >>> 0) / 0xffffffff;
      const seedB = ((idx * 1597334677) >>> 0) / 0xffffffff;
      const tw = Math.sin((t * (1.2 + seedB * 1.8) + seedA * 10) * tau);
      const sp = Math.pow(Math.max(0, (tw - 0.80) / 0.20), 2);
      const col = idx % 3 === 0 ? c1 : idx % 3 === 1 ? c2 : c3;
      return [Math.min(255, Math.round(col[0] * sp + 4)), Math.min(255, Math.round(col[1] * sp + 4)), Math.min(255, Math.round(col[2] * sp + 10))];
    }

    // 8 New Music / Audio-Reactive Shaders (WLED SR & LedFx inspired)
    case "music_gravcentric": {
      const vol = 0.2 + 0.72 * (0.55 * (0.5 + 0.5 * Math.sin(t * 2.4 * tau)) + 0.45 * (0.5 + 0.5 * Math.cos(t * 3.7 * tau + 0.8)));
      const peak = Math.min(0.98, vol + 0.14 * Math.abs(Math.sin(t * 1.2 * tau)));
      const d = Math.abs(ny - 0.5) * 2;
      if (d <= vol) return hsvToRgb(d * 0.55 + t * 0.35 + nx * 0.12, 0.96, 1 - d * 0.25);
      if (Math.abs(d - peak) < 0.08) return [255, 255, 255];
      return [6, 6, 18];
    }
    case "music_energy_burst": {
      const bass = 0.25 + 0.7 * Math.pow(Math.max(0, Math.sin(t * 2 * tau)), 2);
      const mid = 0.2 + 0.65 * (0.5 + 0.5 * Math.sin(t * 3.1 * tau + 1.2));
      const high = 0.15 + 0.6 * (0.5 + 0.5 * Math.cos(t * 4.5 * tau));
      const dc = Math.abs(nx - 0.5) * 2;
      const dv = Math.abs(ny - 0.5) * 2;
      const rCh = c1[0] * Math.max(0, 1 - dc / Math.max(0.05, bass));
      const gCh = c2[1] * Math.max(0, 1 - dv / Math.max(0.05, mid));
      const bCh = c3[2] * Math.max(0, 1 - Math.hypot(dc, dv) / Math.max(0.08, high * 1.4));
      return [
        Math.min(255, Math.round(rCh + gCh * 0.35)),
        Math.min(255, Math.round(rCh * 0.25 + gCh + bCh * 0.4)),
        Math.min(255, Math.round(bCh + rCh * 0.3 + gCh * 0.25)),
      ];
    }
    case "music_scroll_flow": {
      const dc = Math.hypot(nx - 0.5, ny - 0.5) * 2;
      const beatWave = Math.sin((dc * 2.6 * scale - t * 2.8) * tau);
      const bassEnv = 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(t * 2 * tau - dc * 2));
      const v = (0.5 + 0.5 * beatWave) * bassEnv;
      return v > 0.5 ? lerp(c2, c1, (v - 0.5) * 2) : lerp(c3, c2, v * 2);
    }
    case "music_wavelength": {
      const fBass = Math.sin((nx * 2 * scale - t * 2.2) * tau);
      const fMid = Math.sin((nx * 4.5 * scale + t * 3.1) * tau);
      const fHigh = Math.cos((nx * 7 * scale - t * 4) * tau);
      const waveY = 0.5 + 0.22 * fBass + 0.14 * fMid + 0.08 * fHigh;
      const glow = Math.max(0, 1 - Math.abs(ny - waveY) * 5);
      return hsvToRgb(nx * 0.8 + t * 0.45 + 0.15 * fMid, 0.94, 0.1 + 0.9 * Math.pow(glow, 1.4));
    }
    case "music_pitch_spectrum": {
      const band = nx * 6 * scale;
      const bIdx = Math.floor(band);
      const env = 0.2 + 0.78 * (0.5 + 0.5 * Math.sin((t * (1.8 + (bIdx % 4) * 0.6) + bIdx * 0.9) * tau));
      if (ny <= env) return hsvToRgb(band / 6 + t * 0.18 + ny * 0.18, 0.95, 0.45 + 0.55 * (ny / Math.max(0.1, env)));
      const trail = Math.max(0, 1 - (ny - env) * 4.5) * 0.35;
      return hsvToRgb(band / 6 + t * 0.18, 0.9, trail);
    }
    case "music_bpm_strobe": {
      const slot = Math.floor(t * 4);
      const sub = ((t * 4) % 1 + 1) % 1;
      const flash = Math.pow(Math.max(0, 1 - sub * 5), 2);
      const onBeat = slot % 2 === 0 || (sub < 0.2 && slot % 4 === 3);
      if (onBeat && flash > 0.05) {
        const col = slot % 3 === 0 ? c1 : slot % 3 === 1 ? c2 : [255, 255, 255];
        return [Math.round(col[0] * flash), Math.round(col[1] * flash), Math.round(col[2] * flash)];
      }
      return [Math.round(c3[0] * 0.08), Math.round(c3[1] * 0.08), Math.round(c3[2] * 0.12)];
    }
    case "music_audio_halo": {
      const dx = nx - 0.5, dy = ny - 0.5;
      const dist = Math.hypot(dx, dy) * 2;
      const ang = ((Math.atan2(dy, dx) / tau) % 1 + 1) % 1;
      const sector = Math.floor(ang * 12);
      const amp = 0.26 + 0.52 * (0.5 + 0.5 * Math.sin((t * (2 + (sector % 3) * 0.7) + sector * 0.55) * tau));
      if (Math.abs(dist - amp) < 0.11) return hsvToRgb(ang + t * 0.3, 0.96, 1.0);
      if (dist < 0.24 * (0.7 + 0.3 * Math.sin(t * 2 * tau))) return lerp(c1, [255, 255, 255], 0.4);
      const fade = Math.max(0, 1 - dist * 1.1) * 0.18;
      return [Math.round(c3[0] * fade), Math.round(c3[1] * fade), Math.round(c3[2] * fade)];
    }
    case "music_waterfall_geq": {
      const band = Math.min(11, Math.max(0, Math.floor(nx * 12)));
      const lvlNow = 0.15 + 0.8 * (0.5 + 0.5 * Math.sin((t * (1.7 + (band % 5) * 0.45) + band * 0.65) * tau));
      const lvlHist = 0.15 + 0.8 * (0.5 + 0.5 * Math.sin(((t - ny * 0.32) * (1.7 + (band % 5) * 0.45) + band * 0.65) * tau));
      if (ny < 0.14) return hsvToRgb(band / 12 + t * 0.12, 0.95, lvlNow);
      if (Math.abs(ny - lvlNow) < 0.055) return [255, 255, 255];
      return hsvToRgb(band / 12 + ny * 0.22 + t * 0.15, 0.92, lvlHist * Math.max(0.08, 1 - ny * 0.72));
    }

    // 8 New 2D Mapped Shaders (WLED 2D, Pixelblaze 2D, FastLED inspired)
    case "mapped_lissajous": {
      let best = 0, bestU = 0;
      for (let k = 0; k < 14; k++) {
        const tk = t * 1.15 - k * 0.032;
        const lx = 0.5 + 0.38 * Math.sin((3 * tk * scale + 0.5) * tau * 0.35);
        const ly = 0.5 + 0.38 * Math.sin(2 * tk * scale * tau * 0.35);
        const wk = Math.max(0, 1 - Math.hypot(nx - lx, ny - ly) / 0.11) * (1 - k / 15);
        if (wk > best) { best = wk; bestU = k / 14; }
      }
      if (best > 0.04) return lerp(c1, c2, bestU);
      return [Math.round(c3[0] * 0.06), Math.round(c3[1] * 0.06), Math.round(c3[2] * 0.12)];
    }
    case "mapped_dna_spiral": {
      const ang = (ny * 2.4 * scale - t * 0.9) * tau;
      const sx1 = 0.5 + 0.32 * Math.sin(ang);
      const sx2 = 0.5 - 0.32 * Math.sin(ang);
      const g1 = Math.max(0, 1 - Math.abs(nx - sx1) * 7.5);
      const g2 = Math.max(0, 1 - Math.abs(nx - sx2) * 7.5);
      const rungRow = Math.abs((((ny * 8 * scale - t * 2.5) % 1) + 1) % 1 - 0.5);
      const loX = Math.min(sx1, sx2), hiX = Math.max(sx1, sx2);
      const rung = rungRow < 0.16 && nx >= loX && nx <= hiX ? 1 - rungRow * 6 : 0;
      return [
        Math.min(255, Math.round(c1[0] * g1 + c2[0] * g2 + c3[0] * rung * 0.85)),
        Math.min(255, Math.round(c1[1] * g1 + c2[1] * g2 + c3[1] * rung * 0.85)),
        Math.min(255, Math.round(c1[2] * g1 + c2[2] * g2 + c3[2] * rung * 0.85)),
      ];
    }
    case "mapped_metaballs_2d": {
      const b1x = 0.5 + 0.28 * Math.sin(t * 0.9 * tau), b1y = 0.5 + 0.28 * Math.cos(t * 1.1 * tau);
      const b2x = 0.5 + 0.3 * Math.cos(t * 0.7 * tau + 1), b2y = 0.5 + 0.25 * Math.sin(t * 1.3 * tau + 0.5);
      const b3x = 0.5 + 0.22 * Math.sin(t * 1.4 * tau + 2.4), b3y = 0.5 + 0.3 * Math.cos(t * 0.8 * tau + 2);
      const field = (
        0.022 / (Math.pow(nx - b1x, 2) + Math.pow(ny - b1y, 2) + 0.015) +
        0.022 / (Math.pow(nx - b2x, 2) + Math.pow(ny - b2y, 2) + 0.015) +
        0.018 / (Math.pow(nx - b3x, 2) + Math.pow(ny - b3y, 2) + 0.015)
      ) * Math.max(0.5, scale * 0.8);
      const normF = Math.max(0, Math.min(1, (field - 0.85) * 0.65));
      if (normF > 0.15) return hsvToRgb(normF * 0.45 + t * 0.22 + (nx - ny) * 0.12, 0.92, Math.min(1, normF * 1.25));
      return [8, 6, 22];
    }
    case "mapped_raindrops_2d": {
      let energy = 0;
      for (let ri = 0; ri < 3; ri++) {
        const lt = ((t * (0.65 + ri * 0.12) + ri * 0.333) % 1 + 1) % 1;
        const slot = Math.floor(t * 0.65 + ri * 0.333);
        const cx = 0.2 + (((ri * 37 + slot * 53) % 60) + 60) % 60 / 100;
        const cy = 0.2 + (((ri * 29 + slot * 41) % 60) + 60) % 60 / 100;
        const ringD = Math.abs(Math.hypot(nx - cx, ny - cy) - lt * 0.55);
        if (ringD < 0.065) energy += (1 - ringD / 0.065) * (1 - lt);
      }
      const e = Math.max(0, Math.min(1, energy));
      return lerp([5, 14, 34], e < 0.6 ? c2 : c1, e);
    }
    case "mapped_sun_radiation": {
      const dx = nx - 0.5, dy = ny - 0.5;
      const dist = Math.hypot(dx, dy) * 2;
      const rays = 0.5 + 0.5 * Math.sin(Math.atan2(dy, dx) * 10 * scale - t * 2 * tau + dist * 4);
      const flare = Math.max(0, Math.min(1, Math.max(0, 1 - dist * 0.85) * 0.72 + rays * (1 - Math.min(1, dist)) * 0.62));
      if (flare > 0.72) return lerp([255, 190, 40], [255, 255, 220], (flare - 0.72) / 0.28);
      if (flare > 0.32) return lerp(c1, [255, 190, 40], (flare - 0.32) / 0.4);
      return lerp([20, 4, 2], c1, flare / 0.32);
    }
    case "mapped_julia_fractal": {
      let zx = (nx - 0.5) * (2.6 / Math.max(0.4, scale));
      let zy = (ny - 0.5) * (2.6 / Math.max(0.4, scale));
      const cr = 0.7885 * Math.cos(t * 0.45 * tau);
      const ci = 0.7885 * Math.sin(t * 0.45 * tau);
      let iters = 0;
      const maxIter = 10;
      while (zx * zx + zy * zy < 4 && iters < maxIter) {
        const nxt = zx * zx - zy * zy + cr;
        zy = 2 * zx * zy + ci;
        zx = nxt;
        iters++;
      }
      if (iters === maxIter) return [Math.round(c3[0] * 0.2), Math.round(c3[1] * 0.2), Math.round(c3[2] * 0.35)];
      const frac = iters / maxIter;
      return hsvToRgb(frac * 0.85 + t * 0.22, 0.94, 0.25 + 0.75 * frac);
    }
    case "mapped_bouncing_balls": {
      let br = 6, bg = 6, bb = 18;
      for (let bi = 0; bi < 4; bi++) {
        const bx = 0.16 + bi * 0.22 + 0.05 * Math.sin((t * 0.7 + bi) * tau);
        const bounce = Math.abs(Math.sin((t * (1.25 + bi * 0.22) + bi * 0.41) * Math.PI));
        const by = 0.1 + 0.78 * Math.pow(bounce, 0.72);
        const d = Math.hypot(nx - bx, ny - by);
        if (d < 0.12) {
          const k = Math.pow(1 - d / 0.12, 1.3);
          const col = bi % 3 === 0 ? c1 : bi % 3 === 1 ? c2 : c3;
          br = Math.max(br, Math.min(255, Math.round(col[0] * k + 35 * k * k * k)));
          bg = Math.max(bg, Math.min(255, Math.round(col[1] * k + 35 * k * k * k)));
          bb = Math.max(bb, Math.min(255, Math.round(col[2] * k + 35 * k * k * k)));
        }
      }
      return [br, bg, bb];
    }
    case "mapped_twinklefox": {
      const seed = ((idx * 2654435761) >>> 0) / 0xffffffff;
      const tw = Math.pow(0.5 + 0.5 * Math.sin((t * (0.7 + (idx % 7) * 0.18) + seed * 6) * tau), 2.6);
      const palPos = (((seed + ny * 0.35 + t * 0.15) % 1) + 1) % 1;
      const col = palPos < 0.33
        ? lerp(c1, c2, palPos * 3)
        : palPos < 0.66
        ? lerp(c2, c3, (palPos - 0.33) * 3)
        : lerp(c3, [255, 244, 214], (palPos - 0.66) * 3);
      return [Math.min(255, Math.round(col[0] * tw + 6)), Math.min(255, Math.round(col[1] * tw + 5)), Math.min(255, Math.round(col[2] * tw + 12))];
    }

    // 8 New True 3D Volumetric Shaders (depend genuinely on nz!)
    case "vol3d_rotating_plane": {
      const dx = nx - 0.5, dy = ny - 0.5, dz = nz - 0.5;
      const angY = t * 0.85 * tau, angX = Math.sin(t * 0.45 * tau) * 0.9;
      const sd = dx * Math.cos(angY) * Math.cos(angX) + dy * Math.sin(angX) + dz * Math.sin(angY) * Math.cos(angX);
      if (Math.abs(sd) < 0.085 / Math.max(0.5, scale * 0.7)) return [255, 250, 235];
      if (sd > 0) { const f = Math.max(0.22, 1 - sd * 1.4); return [Math.round(c1[0] * f), Math.round(c1[1] * f), Math.round(c1[2] * f)]; }
      const f = Math.max(0.22, 1 + sd * 1.4);
      return [Math.round(c2[0] * f), Math.round(c2[1] * f), Math.round(c2[2] * f)];
    }
    case "vol3d_expanding_spheres": {
      const d3 = Math.hypot(nx - 0.5, ny - 0.5, nz - 0.5) * 2;
      const wave = 0.5 + 0.5 * Math.sin((d3 * 3 * scale - t * 2) * tau);
      return hsvToRgb(d3 * 0.45 + t * 0.25, 0.94, 0.1 + 0.9 * Math.pow(wave, 2.2));
    }
    case "vol3d_barber_pole": {
      const az = Math.atan2(nz - 0.5, nx - 0.5) / tau;
      const st = (((az * 2 + ny * 1.8 * scale - t * 1.1) % 1) + 1) % 1;
      return st < 0.34 ? c1 : st < 0.66 ? [250, 245, 240] : c2;
    }
    case "vol3d_beacon_lighthouse": {
      const az = Math.atan2(nz - 0.5, nx - 0.5);
      const beamAng = t * 1.2 * tau;
      const diff1 = Math.abs(Math.atan2(Math.sin(az - beamAng), Math.cos(az - beamAng)));
      const diff2 = Math.abs(Math.atan2(Math.sin(az - (beamAng + Math.PI)), Math.cos(az - (beamAng + Math.PI))));
      const b1 = Math.pow(Math.max(0, 1 - diff1 / 0.55), 2);
      const b2 = Math.pow(Math.max(0, 1 - diff2 / 0.55), 2);
      return [
        Math.min(255, Math.round(c1[0] * b1 + c2[0] * b2 + 8)),
        Math.min(255, Math.round(c1[1] * b1 + c2[1] * b2 + 8)),
        Math.min(255, Math.round(c1[2] * b1 + c2[2] * b2 + 20)),
      ];
    }
    case "vol3d_gyro_rings": {
      const dx = nx - 0.5, dy = ny - 0.5, dz = nz - 0.5;
      const a1 = t * 0.9 * tau, a2 = t * 1.25 * tau, a3 = t * 0.65 * tau;
      const y1 = dy * Math.cos(a1) - dz * Math.sin(a1), z1 = dy * Math.sin(a1) + dz * Math.cos(a1);
      const g1 = Math.max(0, 1 - Math.hypot(Math.hypot(dx, y1) - 0.36, z1) * 9);
      const x2 = dx * Math.cos(a2) - dz * Math.sin(a2), z2 = dx * Math.sin(a2) + dz * Math.cos(a2);
      const g2 = Math.max(0, 1 - Math.hypot(Math.hypot(dy, z2) - 0.32, x2) * 9);
      const x3 = dx * Math.cos(a3) - dy * Math.sin(a3), y3 = dx * Math.sin(a3) + dy * Math.cos(a3);
      const g3 = Math.max(0, 1 - Math.hypot(Math.hypot(x3, dz) - 0.28, y3) * 9);
      return [
        Math.min(255, Math.round(c1[0] * g1 + c2[0] * g2 + c3[0] * g3 + 6)),
        Math.min(255, Math.round(c1[1] * g1 + c2[1] * g2 + c3[1] * g3 + 6)),
        Math.min(255, Math.round(c1[2] * g1 + c2[2] * g2 + c3[2] * g3 + 16)),
      ];
    }
    case "vol3d_cube_wireframe": {
      const dx = nx - 0.5, dy = ny - 0.5, dz = nz - 0.5;
      const ay = t * 0.55 * tau, ax = t * 0.35 * tau;
      const rx = dx * Math.cos(ay) - dz * Math.sin(ay);
      const rz0 = dx * Math.sin(ay) + dz * Math.cos(ay);
      const ry = dy * Math.cos(ax) - rz0 * Math.sin(ax);
      const rz = dy * Math.sin(ax) + rz0 * Math.cos(ax);
      const edge = (Math.abs(rx) < 0.055 ? 1 : 0) + (Math.abs(ry) < 0.055 ? 1 : 0) + (Math.abs(rz) < 0.055 ? 1 : 0);
      if (edge >= 2) return [255, 255, 255];
      const oct = (rx >= 0 ? 1 : 0) + (ry >= 0 ? 2 : 0) + (rz >= 0 ? 4 : 0);
      return hsvToRgb(oct / 8 + t * 0.2, 0.9, 0.72);
    }
    case "vol3d_volumetric_fireworks": {
      let br = 6, bg = 6, bb = 18;
      for (let bi = 0; bi < 3; bi++) {
        const lt = ((t * 0.75 + bi * 0.333) % 1 + 1) % 1;
        const cx = 0.25 + bi * 0.25;
        const cy = 0.35 + 0.3 * Math.sin(bi * 2.1 + 0.5);
        const cz = 0.25 + ((bi * 0.3) % 0.5);
        if (lt < 0.2) {
          if (Math.hypot(nx - cx, ny - (lt / 0.2) * cy, nz - cz) < 0.09) br = bg = bb = 255;
        } else {
          const prog = (lt - 0.2) / 0.8;
          const shell = Math.abs(Math.hypot(nx - cx, ny - (cy - prog * 0.14), nz - cz) - prog * 0.48);
          if (shell < 0.075) {
            const [r, g, b] = hsvToRgb(bi * 0.31 + t * 0.25, 0.95, (1 - prog) * (1 - shell / 0.075));
            br = Math.max(br, r); bg = Math.max(bg, g); bb = Math.max(bb, b);
          }
        }
      }
      return [br, bg, bb];
    }
    case "vol3d_starfield_warp": {
      const dx = nx - 0.5, dy = ny - 0.5;
      const r2 = Math.hypot(dx, dy);
      const ang = ((Math.atan2(dy, dx) / tau) % 1 + 1) % 1;
      const sector = Math.floor(ang * 16);
      const zFlow = (((nz + t * (1.4 + (sector % 4) * 0.3)) % 1) + 1) % 1;
      const streak = Math.sin((r2 * 4 * scale - t * 2.6 + sector * 0.7) * tau);
      if (streak > 0.78 && zFlow > 0.35) {
        const k = ((streak - 0.78) / 0.22) * zFlow;
        const col = sector % 2 === 0 ? c2 : c1;
        return [
          Math.min(255, Math.round(col[0] * k + 80 * k * k)),
          Math.min(255, Math.round(col[1] * k + 80 * k * k)),
          Math.min(255, Math.round(col[2] * k + 110 * k * k)),
        ];
      }
      const glow = zFlow * 0.08;
      return [Math.min(255, Math.round(c3[0] * glow + 4)), Math.min(255, Math.round(c3[1] * glow + 6)), Math.min(255, Math.round(c3[2] * glow + 18))];
    }
    default:
      return hsvToRgb(ny + t, 1.0, 1.0);
  }
}

const _imgDataCache = new WeakMap();

/**
 * Adaptive-resolution HD canvas renderer mirroring Twinkly's mobile app:
 * - "hd_shader": silky-smooth ImageData (96x96 tiles / 192x192 main preview)
 * - "pixel_matrix": crisp glowing rounded LEDs on 16x16/20x20 grid (160px / 256px canvas)
 * - "fine_particles": ultra-fine pinpoint sparkles with subtle bloom (160px / 256px canvas)
 */
export function renderEffectCanvas(canvas, preset, params, phase, renderStyle = "", isMainPreview = false) {
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const style = resolveRenderStyle(preset, renderStyle);

  if (style === "hd_shader") {
    const res = isMainPreview ? 224 : 112;
    if (canvas.width !== res || canvas.height !== res) {
      canvas.width = res;
      canvas.height = res;
      _imgDataCache.delete(canvas);
    }
    canvas.style.imageRendering = "auto";
    let imgData = _imgDataCache.get(canvas);
    if (!imgData || imgData.width !== res) {
      imgData = ctx.createImageData(res, res);
      _imgDataCache.set(canvas, imgData);
    }
    const data = imgData.data;
    let idx = 0, off = 0;
    for (let gy = 0; gy < res; gy++) {
      const ny = 1 - (gy + 0.5) / res;
      for (let gx = 0; gx < res; gx++) {
        const nx = (gx + 0.5) / res;
        const [r, g, b] = computeEffectColor(preset, idx++, nx, ny, 0.5, true, phase, params);
        data[off++] = r;
        data[off++] = g;
        data[off++] = b;
        data[off++] = 255;
      }
    }
    ctx.putImageData(imgData, 0, 0);
    return;
  }

  const size = isMainPreview ? 256 : 160;
  if (canvas.width !== size || canvas.height !== size) {
    canvas.width = size;
    canvas.height = size;
  }
  canvas.style.imageRendering = "auto";
  ctx.fillStyle = "#06040e";
  ctx.fillRect(0, 0, size, size);

  if (style === "pixel_matrix") {
    const grid = isMainPreview ? 20 : 16;
    const cell = size / grid;
    const inset = cell * 0.08;
    const draw = cell - inset * 2;
    let idx = 0;
    for (let gy = 0; gy < grid; gy++) {
      const ny = 1 - (gy + 0.5) / grid;
      for (let gx = 0; gx < grid; gx++) {
        const nx = (gx + 0.5) / grid;
        const [r, g, b] = computeEffectColor(preset, idx++, nx, ny, 0.5, true, phase, params);
        ctx.fillStyle = `rgb(${r},${g},${b})`;
        ctx.fillRect(gx * cell + inset, gy * cell + inset, draw, draw);
      }
    }
    return;
  }

  // "fine_particles": crisp ultra-fine pinpoint LED sparkles with gentle radial bloom
  const count = isMainPreview ? 260 : 160;
  const speed = Number(params?.speed) || 1.0;
  const t = phase * speed;
  const tau = Math.PI * 2;
  const c1 = hexToRgb(params?.primary_color || "#fde68a");
  const c2 = hexToRgb(params?.secondary_color || "#ffffff");
  const c3 = hexToRgb(params?.tertiary_color || "#38bdf8");

  for (let i = 0; i < count; i++) {
    const sx = (((i * 2654435761) >>> 0) / 0xffffffff);
    const syBase = (((i * 1597334677) >>> 0) / 0xffffffff);
    const sPh = (((i * 2246822519) >>> 0) / 0xffffffff);
    let sy = syBase;
    if (preset === "snow") {
      sy = (syBase + t * (0.28 + (i % 4) * 0.09)) % 1;
    } else if (preset === "shooting_star") {
      const diag = (t * 0.7 + sPh) % 1;
      const rx = ((sx + diag) % 1) * size;
      const ry = ((syBase + diag * 0.65) % 1) * size;
      if (i % 20 === 0) {
        ctx.strokeStyle = `rgba(${c1[0]},${c1[1]},${c1[2]},0.85)`;
        ctx.lineWidth = isMainPreview ? 2 : 1.4;
        ctx.beginPath();
        ctx.moveTo(rx, ry);
        ctx.lineTo(rx - 18, ry - 11);
        ctx.stroke();
      }
      sy = syBase;
    }

    const tw = Math.pow(Math.max(0, Math.sin((t * (1.1 + sPh * 1.4) + sPh * 8) * tau)), preset === "confetti_party" ? 2 : 3);
    if (tw < 0.06) continue;
    const col =
      preset === "snow"
        ? [225, 240, 255]
        : preset === "confetti_party"
        ? hsvToRgb(sPh * 3 + t * 0.25, 0.95, 1.0)
        : i % 3 === 0
        ? c1
        : i % 3 === 1
        ? c2
        : c3;

    const px = sx * size;
    const py = sy * size;
    const rad = (isMainPreview ? 2.4 : 1.8) * (0.55 + tw * 0.9);
    const grad = ctx.createRadialGradient(px, py, 0, px, py, rad * 2.4);
    grad.addColorStop(0, `rgba(255,255,255,${Math.min(1, tw * 0.95)})`);
    grad.addColorStop(0.35, `rgba(${col[0]},${col[1]},${col[2]},${Math.min(1, tw * 0.9)})`);
    grad.addColorStop(1, `rgba(${col[0]},${col[1]},${col[2]},0)`);
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(px, py, rad * 2.4, 0, tau);
    ctx.fill();
  }
}

export function renderTileFrame(canvas, preset, params, phase, _gridSize = 0, renderStyle = "") {
  renderEffectCanvas(canvas, preset, params, phase, renderStyle, false);
}

export function renderSquarePreview(canvas, preset, params, phase, renderStyle = "") {
  renderEffectCanvas(canvas, preset, params, phase, renderStyle, true);
}
