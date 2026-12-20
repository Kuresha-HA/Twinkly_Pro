/**
 * Automated Node.js unit tests for pure-JS GIF decoder & preview renderer geometry/sampling.
 * Run with: node tests/test_frontend_renderer.mjs
 */

import assert from "node:assert/strict";
import {
  decodeGifFrames,
  sampleDecodedGif,
} from "../custom_components/twinkly_pro/frontend/gif_decoder.js";
import {
  projectGarlandGeometry,
  sampleMediaPixel,
} from "../custom_components/twinkly_pro/frontend/preview_renderer.js";
import { computeEffectColor } from "../custom_components/twinkly_pro/frontend/effects_engine.js";

/**
 * Simple LSB-first LZW encoder for 4-color GIFs (minCodeSize = 2, clear=4, eoi=5).
 * Produces valid GIF89a image sub-blocks.
 */
function encodeLzwSubBlocks(indices, minCodeSize = 2) {
  const clearCode = 1 << minCodeSize;
  const eoiCode = clearCode + 1;
  let codeSize = minCodeSize + 1;
  let nextCode = eoiCode + 1;
  const dict = new Map();

  let bitBuf = 0;
  let bitCount = 0;
  const out = [];

  const emit = (code) => {
    bitBuf |= code << bitCount;
    bitCount += codeSize;
    while (bitCount >= 8) {
      out.push(bitBuf & 0xff);
      bitBuf >>>= 8;
      bitCount -= 8;
    }
  };

  emit(clearCode);
  let prefix = String(indices[0]);
  for (let i = 1; i < indices.length; i++) {
    const ch = String(indices[i]);
    const combined = `${prefix},${ch}`;
    if (dict.has(combined)) {
      prefix = combined;
    } else {
      const code = prefix.includes(",") ? dict.get(prefix) : Number(prefix);
      emit(code);
      if (nextCode < 4096) {
        dict.set(combined, nextCode++);
        if (nextCode > 1 << codeSize && codeSize < 12) {
          codeSize++;
        }
      }
      prefix = ch;
    }
  }
  emit(prefix.includes(",") ? dict.get(prefix) : Number(prefix));
  emit(eoiCode);
  if (bitCount > 0) out.push(bitBuf & 0xff);

  const blocks = [minCodeSize];
  for (let p = 0; p < out.length; p += 255) {
    const slice = out.slice(p, Math.min(p + 255, out.length));
    blocks.push(slice.length, ...slice);
  }
  blocks.push(0); // block terminator
  return blocks;
}

function makeTestBurstGif() {
  const w = 8;
  const h = 8;
  const bytes = [];
  const pushU16 = (v) => bytes.push(v & 0xff, (v >> 8) & 0xff);

  // Header: GIF89a
  bytes.push(0x47, 0x49, 0x46, 0x38, 0x39, 0x61);
  // Logical Screen Descriptor: 8x8, GCT flag=1, color res=1, size=1 (4 colors)
  pushU16(w);
  pushU16(h);
  bytes.push(0x91, 0x00, 0x00);
  // Global Color Table (4 RGB entries):
  // 0: Black (0, 0, 0)
  // 1: Hot Pink (255, 0, 180)
  // 2: Cyan (0, 240, 255)
  // 3: Orange (255, 140, 0)
  bytes.push(
    0, 0, 0,
    255, 0, 180,
    0, 240, 255,
    255, 140, 0
  );

  const addFrame = (pixels, delayCs, disposal = 1) => {
    // Graphic Control Extension
    bytes.push(0x21, 0xf9, 0x04, (disposal & 0x07) << 2);
    pushU16(delayCs);
    bytes.push(0x00, 0x00);
    // Image Descriptor
    bytes.push(0x2c);
    pushU16(0);
    pushU16(0);
    pushU16(w);
    pushU16(h);
    bytes.push(0x00);
    bytes.push(...encodeLzwSubBlocks(pixels, 2));
  };

  // Frame 0: 100% black (mimics Shared Burst / Fireworks lead-in frame!)
  addFrame(new Array(w * h).fill(0), 10, 1);

  // Frame 1: Bright Pink top half, Cyan bottom half
  const f1 = new Array(w * h).fill(0).map((_, i) => (i < (w * h) / 2 ? 1 : 2));
  addFrame(f1, 10, 2); // disposal=2 (restore to background/transparent)

  // Frame 2: Solid Orange burst
  addFrame(new Array(w * h).fill(3), 10, 1);

  // Trailer
  bytes.push(0x3b);
  return new Uint8Array(bytes);
}

// -----------------------------------------------------------------------------
// Test 1: Pure-JS animated GIF decoding & frame stepping (works without ImageDecoder)
// -----------------------------------------------------------------------------
const gifBytes = makeTestBurstGif();
const decoded = decodeGifFrames(gifBytes, { targetSize: 16, maxFrames: 30 });
assert.ok(decoded, "GIF must decode cleanly");
assert.equal(decoded.frames.length, 3, "Expected 3 frames in synthetic Burst GIF");
assert.equal(decoded.width, 16);
assert.equal(decoded.height, 16);
assert.equal(decoded.totalMs, 300);

// Frame 0 at t=10ms: black
const s0 = sampleDecodedGif(decoded, 10);
assert.equal(s0.frameIndex, 0);
assert.deepEqual(sampleMediaPixel(s0.data, s0.size, 0.5, 0.5, true), [0, 0, 0, true]);

// Frame 1 at t=110ms: pink on top (v=0.9), cyan on bottom (v=0.1)
const s1 = sampleDecodedGif(decoded, 110);
assert.equal(s1.frameIndex, 1);
assert.deepEqual(sampleMediaPixel(s1.data, s1.size, 0.5, 0.9, true), [255, 0, 180, true]);
assert.deepEqual(sampleMediaPixel(s1.data, s1.size, 0.5, 0.1, true), [0, 240, 255, true]);

// Frame 2 at t=210ms: solid orange
const s2 = sampleDecodedGif(decoded, 210);
assert.equal(s2.frameIndex, 2);
assert.deepEqual(sampleMediaPixel(s2.data, s2.size, 0.5, 0.5, true), [255, 140, 0, true]);

// Loop wrap-around at t=410ms -> Frame 1
const sWrap = sampleDecodedGif(decoded, 410);
assert.equal(sWrap.frameIndex, 1);

// Out-of-bounds (contain mode margin) returns [0, 0, 0, false]
assert.deepEqual(sampleMediaPixel(s2.data, s2.size, 1.5, 0.5, false), [0, 0, 0, false]);

// Reject invalid headers safely
assert.equal(decodeGifFrames(new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])), null);

// -----------------------------------------------------------------------------
// Test 2: GIF transparency + disposal=2 (restore background)
// -----------------------------------------------------------------------------
{
  const b = [];
  const u16 = (v) => b.push(v & 0xff, (v >> 8) & 0xff);
  b.push(0x47, 0x49, 0x46, 0x38, 0x39, 0x61);
  u16(4); u16(4); b.push(0x91, 0x00, 0x00);
  b.push(0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255);
  // Frame 0: solid red, disposal=2
  b.push(0x21, 0xf9, 0x04, 0x08); u16(10); b.push(0x00, 0x00);
  b.push(0x2c); u16(0); u16(0); u16(4); u16(4); b.push(0x00);
  b.push(...encodeLzwSubBlocks(new Array(16).fill(1), 2));
  // Frame 1: all transparent (index 0) except pixel 0 = green
  const f1 = new Array(16).fill(0); f1[0] = 2;
  b.push(0x21, 0xf9, 0x04, 0x05); u16(10); b.push(0x00, 0x00);
  b.push(0x2c); u16(0); u16(0); u16(4); u16(4); b.push(0x00);
  b.push(...encodeLzwSubBlocks(f1, 2));
  b.push(0x3b);
  const d2 = decodeGifFrames(new Uint8Array(b), { targetSize: 8, maxFrames: 10 });
  assert.ok(d2 && d2.frames.length === 2);
  // Bottom-right corner of Frame 1 must be cleared to (0,0,0) because Frame 0 used disposal=2
  const fr1 = sampleDecodedGif(d2, 150);
  assert.deepEqual(sampleMediaPixel(fr1.data, fr1.size, 0.9, 0.1, true), [0, 0, 0, true]);
  assert.deepEqual(sampleMediaPixel(fr1.data, fr1.size, 0.05, 0.95, true), [0, 255, 0, true]);
}

// -----------------------------------------------------------------------------
// Test 3: Curtain aspect-ratio preservation in projectGarlandGeometry()
// -----------------------------------------------------------------------------
const curtainCoords = [];
for (let col = 0; col < 20; col++) {
  for (let row = 0; row < 20; row++) {
    curtainCoords.push({
      x: -0.8 + (1.6 * col) / 19,
      y: 1.0 - row / 19,
      z: 0.0,
    });
  }
}
const proj = projectGarlandGeometry(curtainCoords, 300, 300, 0, 22);
assert.equal(proj.length, 400);
let minPx = Infinity, maxPx = -Infinity, minPy = Infinity, maxPy = -Infinity;
for (const p of proj) {
  minPx = Math.min(minPx, p.px);
  maxPx = Math.max(maxPx, p.px);
  minPy = Math.min(minPy, p.py);
  maxPy = Math.max(maxPy, p.py);
}
assert.ok(minPx >= 21.9 && maxPx <= 278.1, `Curtain X bounds out of padding: ${minPx}..${maxPx}`);
assert.ok(minPy >= 21.9 && maxPy <= 278.1, `Curtain Y bounds out of padding: ${minPy}..${maxPy}`);
const ratio = (maxPx - minPx) / (maxPy - minPy);
assert.ok(Math.abs(ratio - 1.6) < 0.05, `Expected aspect ratio ~1.6, got ${ratio}`);

// -----------------------------------------------------------------------------
// Test 4: All 24 new Music / Mapped 2D / Volumetric 3D shaders in effects_engine.js
// -----------------------------------------------------------------------------
const NEW_PRESETS = [
  "music_gravcentric", "music_energy_burst", "music_scroll_flow", "music_wavelength",
  "music_pitch_spectrum", "music_bpm_strobe", "music_audio_halo", "music_waterfall_geq",
  "mapped_lissajous", "mapped_dna_spiral", "mapped_metaballs_2d", "mapped_raindrops_2d",
  "mapped_sun_radiation", "mapped_julia_fractal", "mapped_bouncing_balls", "mapped_twinklefox",
  "vol3d_rotating_plane", "vol3d_expanding_spheres", "vol3d_barber_pole", "vol3d_beacon_lighthouse",
  "vol3d_gyro_rings", "vol3d_cube_wireframe", "vol3d_volumetric_fireworks", "vol3d_starfield_warp",
];
for (const preset of NEW_PRESETS) {
  const rgb = computeEffectColor(preset, 7, 0.72, 0.52, 0.15, true, 0.25, {
    speed: 1.0, scale: 1.0, primary_color: "#ff007f", secondary_color: "#00e5ff", tertiary_color: "#7c00ff",
  });
  assert.equal(rgb.length, 3, `${preset} must return [r, g, b]`);
  for (const ch of rgb) {
    assert.ok(Number.isFinite(ch) && ch >= 0 && ch <= 255, `${preset} channel out of bounds: ${ch}`);
  }
  if (preset.startsWith("vol3d_")) {
    let varied = false;
    for (const ph of [0.05, 0.22, 0.41, 0.63, 0.81]) {
      const a = computeEffectColor(preset, 0, 0.72, 0.52, 0.12, true, ph, {});
      const b = computeEffectColor(preset, 0, 0.72, 0.52, 0.55, true, ph, {});
      if (a[0] !== b[0] || a[1] !== b[1] || a[2] !== b[2]) { varied = true; break; }
    }
    assert.ok(varied, `JS 3D shader ${preset} must depend on nz`);
  }
}

console.log("FRONTEND_RENDERER_TESTS_OK: all assertions passed");
