/**
 * Twinkly Studio Pro — Shared 2D/3D Effect Shader Engine & 3-Mode Coordinate Mapper
 * Mirrors Python twinkly_client/movie_encoder.py for accurate live previews & tiles.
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

const HEART_BITMAP = [
  "00000000",
  "01100110",
  "11111111",
  "11211111",
  "11111111",
  "01111110",
  "00111100",
  "00011000",
];

const ARCADE_BITMAP = [
  "00100100",
  "00011000",
  "01111110",
  "11211211",
  "11111111",
  "10111101",
  "10100101",
  "00011000",
];

const PUMPKIN_BITMAP = [
  "00022000",
  "00020000",
  "01111110",
  "11211211",
  "11111111",
  "12122121",
  "01111110",
  "00111100",
];

export function hexToRgb(hex, fallback = [255, 0, 127]) {
  const clean = String(hex || "").replace("#", "").trim();
  if (clean.length === 6) {
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    if (Number.isFinite(r) && Number.isFinite(g) && Number.isFinite(b)) {
      return [r, g, b];
    }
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

/**
 * Compute bounding box and map each LED coordinate into effect space `(u, v, w, inBounds)`.
 * Matches Python `map_coordinates()` for `"cover"`, `"contain"`, and `"stretch"`.
 */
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
      const w = (c.z - minZ) / spanZ;
      return { u, v, w, inBounds: u >= 0 && u <= 1 && v >= 0 && v <= 1 };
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
          const fl = Math.max(0, 1 - Math.hypot(dx / 0.055, dy));
          best = Math.max(best, fl);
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
          const ry = (lt / 0.25) * cy;
          if (Math.hypot(nx - cx, ny - ry) < 0.07) br = bg = bb = 255;
        } else {
          const prog = (lt - 0.25) / 0.75;
          const d = Math.abs(Math.hypot(nx - cx, ny - cy) - prog * 0.42);
          if (d < 0.07) {
            const fade = (1 - prog) * (1 - d / 0.07);
            const [r, g, b] = hsvToRgb(bi * 0.31 + t * 0.2, 0.95, fade);
            br = Math.max(br, r);
            bg = Math.max(bg, g);
            bb = Math.max(bb, b);
          }
        }
      }
      return [br, bg, bb];
    }

    case "confetti_party": {
      const seed = ((idx * 2654435761) & 0xffff) / 0xffff;
      const pop = Math.max(0, Math.sin((t * 2.4 + seed * 12) * tau));
      if (pop > 0.55) return hsvToRgb(seed * 3 + t * 0.3, 0.92, (pop - 0.55) / 0.45);
      return [14, 10, 26];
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
      const v =
        (Math.sin((nx * 3.5 * scale + t) * tau) +
          Math.sin((ny * 3.5 * scale - t * 0.7) * tau) +
          Math.sin(((nx - ny) * 2.5 * scale + t * 0.5) * tau)) /
        3;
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
      if (gx < 0.09 || gy < 0.09) return lerp(c1, c2, ny);
      return [10, 6, 26];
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
      if (v === 1) return hsvToRgb(t * 0.5 + ny * 0.3, 0.95, 1.0);
      return [6, 8, 22];
    }

    case "helix_3d": {
      const ang = ny * 3 * scale * tau + t * tau;
      const g1 = Math.max(0, 1 - Math.abs(nx - (0.5 + 0.36 * Math.sin(ang))) * 7);
      const g2 = Math.max(0, 1 - Math.abs(nx - (0.5 + 0.36 * Math.sin(ang + Math.PI))) * 7);
      return [
        Math.min(255, Math.round(c1[0] * g1 + c2[0] * g2)),
        Math.min(255, Math.round(c1[1] * g1 + c2[1] * g2)),
        Math.min(255, Math.round(c1[2] * g1 + c2[2] * g2)),
      ];
    }

    case "vortex_3d": {
      const dx = nx - 0.5;
      const dy = ny - 0.5;
      const dist = Math.hypot(dx, dy);
      const ang = Math.atan2(dy, dx) / tau;
      return hsvToRgb(ang + dist * 2.2 * scale - t, 0.95, 0.35 + 0.65 * (0.5 + 0.5 * Math.sin((dist * 6 - t * 2) * tau)));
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
      if (dist <= amp) return hsvToRgb(0.35 - dist * 0.35, 0.95, 1.0);
      return [8, 10, 22];
    }

    case "music_frequency_waves": {
      const w1 = 0.5 + 0.35 * Math.sin((nx * 3 * scale + t * 2) * tau);
      const w2 = 0.5 + 0.25 * Math.sin((nx * 5 * scale - t * 2.8) * tau);
      const d1 = Math.max(0, 1 - Math.abs(ny - w1) * 6.5);
      const d2 = Math.max(0, 1 - Math.abs(ny - w2) * 6.5);
      return [
        Math.min(255, Math.round(c2[0] * d1 + c1[0] * d2)),
        Math.min(255, Math.round(c2[1] * d1 + c1[1] * d2)),
        Math.min(255, Math.round(c2[2] * d1 + c1[2] * d2)),
      ];
    }

    case "music_bass_ripples": {
      const dist = Math.hypot(nx - 0.5, ny - 0.5) * 2;
      const ring = 0.5 + 0.5 * Math.sin((dist * 3.2 * scale - t * 2.4) * tau);
      return hsvToRgb(dist * 0.4 + t * 0.5, 0.94, Math.pow(ring, 1.8));
    }

    case "music_psychedelica": {
      const v = Math.sin((nx * 5 * scale + t * 1.8) * tau) * Math.cos((ny * 5 * scale - t * 1.4) * tau);
      return hsvToRgb(v * 0.5 + 0.5 + t * 0.7, 1.0, 0.35 + 0.65 * Math.abs(v));
    }

    case "music_red_vertigo": {
      const spin = (nx - 0.5) * Math.cos(t * tau) + (ny - 0.5) * Math.sin(t * tau);
      const st = 0.5 + 0.5 * Math.sin((spin * 10 * scale - t * 2) * tau);
      if (st > 0.55) return [255, 18, 28];
      return [Math.round(240 * st), Math.round(240 * st), Math.round(245 * st)];
    }

    case "music_dancing_bands": {
      const band = Math.floor(ny * 6);
      const shift = 0.3 * Math.sin((t * (1.2 + band * 0.2) + band * 0.6) * tau);
      const wave = 0.5 + 0.5 * Math.sin(((nx + shift) * 2.5 * scale) * tau);
      return hsvToRgb(band * 0.16 + t * 0.35, 0.92, Math.pow(wave, 1.6));
    }

    default:
      return hsvToRgb(ny + t, 1.0, 1.0);
  }
}

export const PIXEL_ART_PRESETS = new Set([
  "pixel_heart",
  "pixel_arcade",
  "halloween_pumpkin",
  "snake",
  "bright_twinkle",
  "snow",
  "equalizer_bars",
  "matrix_rain",
]);

export function isPixelArtPreset(preset) {
  return PIXEL_ART_PRESETS.has(String(preset || ""));
}

const _imgDataCache = new WeakMap();

function _renderSeamlessSquare(canvas, preset, params, phase, res) {
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  if (canvas.width !== res || canvas.height !== res) {
    canvas.width = res;
    canvas.height = res;
    _imgDataCache.delete(canvas);
  }
  const desiredRender = isPixelArtPreset(preset) ? "pixelated" : "auto";
  if (canvas.style.imageRendering !== desiredRender) {
    canvas.style.imageRendering = desiredRender;
  }

  let imgData = _imgDataCache.get(canvas);
  if (!imgData || imgData.width !== res || imgData.height !== res) {
    imgData = ctx.createImageData(res, res);
    _imgDataCache.set(canvas, imgData);
  }
  const data = imgData.data;

  let idx = 0;
  let off = 0;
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
}

/**
 * Draw a seamless edge-to-edge animated 1:1 square gallery tile (no grid lines or gaps).
 */
export function renderTileFrame(canvas, preset, params, phase, gridSize = 0) {
  const res = gridSize || (isPixelArtPreset(preset) ? 16 : 32);
  _renderSeamlessSquare(canvas, preset, params, phase, res);
}

/**
 * Draw a high-resolution seamless 1:1 square preview matching the Twinkly mobile app.
 */
export function renderSquarePreview(canvas, preset, params, phase) {
  const res = isPixelArtPreset(preset) ? 32 : 64;
  _renderSeamlessSquare(canvas, preset, params, phase, res);
}
