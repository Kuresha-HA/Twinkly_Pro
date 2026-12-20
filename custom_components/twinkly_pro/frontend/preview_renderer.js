/**
 * Twinkly Studio Pro v0.10.0 — Unified Preview Renderer
 * Handles both Square HD Previews and Real-Time Garland LED Projections:
 *   - Pure-JS animated GIF87a/89a decoding (works on HTTP LAN & HTTPS)
 *   - Shadow-DOM-mounted <video> sampler (no crossOrigin stall on same-origin /api/ URLs)
 *   - Optional ImageDecoder fast path for animated WebP on Secure Contexts
 *   - Realistic LED bulb silhouettes (unlit bulbs stay visible on black frames)
 *   - Zero wrong-shader flashing while media frames are loading
 */

import {
  computeEffectColor,
  mapNormalizedCoords,
  renderSquarePreview,
} from "./effects_engine.js?v=0.10.0";
import { decodeGifFrames, sampleDecodedGif } from "./gif_decoder.js?v=0.10.0";

const SAMPLER_SIZE = 64;
const MAX_CACHE_ENTRIES = 16;

function isSafeUrl(val) {
  const s = String(val || "").trim();
  return (
    /^https?:\/\//i.test(s) ||
    s.startsWith("/api/twinkly_pro/media/") ||
    s.startsWith("/twinkly_pro_media/")
  );
}

/**
 * Project raw 2D/3D LED coordinates onto a canvas preserving true physical aspect ratio.
 */
export function projectGarlandGeometry(rawCoords, canvasW, canvasH, orbitAngle = 0, pad = 22) {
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
  const spanZ = maxZ - minZ;
  const midX = (minX + maxX) * 0.5;
  const midY = (minY + maxY) * 0.5;
  const midZ = (minZ + maxZ) * 0.5;
  const cosA = Math.cos(orbitAngle);
  const sinA = Math.sin(orbitAngle);
  const maxSpan = Math.max(spanX, spanY, 1e-6);
  const drawSize = Math.min(canvasW, canvasH) - pad * 2;
  const scale = drawSize / maxSpan;
  const halfW = canvasW * 0.5;
  const halfH = canvasH * 0.5;

  const out = new Array(rawCoords.length);
  for (let i = 0; i < rawCoords.length; i++) {
    const c = rawCoords[i];
    const dx = c.x - midX;
    const dz = c.z - midZ;
    const rx = dx * cosA - dz * sinA;
    const rz = dx * sinA + dz * cosA;
    const depthNorm = spanZ > 1e-4 ? Math.max(0, Math.min(1, rz / spanZ + 0.5)) : 0.5;
    out[i] = {
      px: halfW + rx * scale,
      py: halfH - (c.y - midY) * scale,
      depthNorm,
    };
  }
  return out;
}

/**
 * Sample a single LED RGB pixel from an RGBA square buffer using normalized (u, v) coords.
 * Returns `[r, g, b, inBounds]`.
 */
export function sampleMediaPixel(rgbaData, size, u, v, inBounds) {
  if (!inBounds || !rgbaData || size < 1) {
    return [0, 0, 0, false];
  }
  const maxIdx = size - 1;
  const gx = Math.max(0, Math.min(maxIdx, Math.round(u * maxIdx)));
  const gy = Math.max(0, Math.min(maxIdx, Math.round((1.0 - v) * maxIdx)));
  const off = (gy * size + gx) * 4;
  return [rgbaData[off] || 0, rgbaData[off + 1] || 0, rgbaData[off + 2] || 0, true];
}

export class TwinklyPreviewRenderer {
  /**
   * @param {ShadowRoot} shadowRoot
   * @param {() => string} getAccessTokenFn
   */
  constructor(shadowRoot, getAccessTokenFn) {
    this._shadowRoot = shadowRoot;
    this._getAccessToken = typeof getAccessTokenFn === "function" ? getAccessTokenFn : () => "";
    this._samplerCanvas = document.createElement("canvas");
    this._samplerCanvas.width = SAMPLER_SIZE;
    this._samplerCanvas.height = SAMPLER_SIZE;
    this._samplerCtx = this._samplerCanvas.getContext("2d", { willReadFrequently: true });

    this._cache = new Map(); // url -> { kind, decoded?, frame?, frameCount }
    this._loading = new Set();
    this._videoEl = null;
    this._videoUrl = "";
    this._videoBlobFallbackTried = new Set();
    this._videoErrorUrls = new Set();
    this._blobUrls = [];
  }

  _isSameOrigin(url) {
    return typeof url === "string" && url.startsWith("/");
  }

  _storeCache(url, entry) {
    if (this._cache.has(url)) this._cache.delete(url);
    if (this._cache.size >= MAX_CACHE_ENTRIES) {
      const oldest = this._cache.keys().next().value;
      if (oldest !== undefined) this._cache.delete(oldest);
    }
    this._cache.set(url, entry);
  }

  async _fetchBytes(url) {
    const first = await fetch(url, { credentials: "same-origin" });
    if (first.ok) return first;
    if ((first.status === 401 || first.status === 403) && this._isSameOrigin(url)) {
      const tok = this._getAccessToken();
      if (tok) {
        return fetch(url, {
          credentials: "same-origin",
          headers: { Authorization: `Bearer ${tok}` },
        });
      }
    }
    return first;
  }

  _ensureSamplerHost() {
    let host = this._shadowRoot?.querySelector("#preview-sampler-host");
    if (!host && this._shadowRoot) {
      host = document.createElement("div");
      host.id = "preview-sampler-host";
      host.setAttribute("aria-hidden", "true");
      host.style.cssText =
        "position:fixed;left:-9999px;top:-9999px;width:64px;height:64px;opacity:0.01;pointer-events:none;overflow:hidden;";
      this._shadowRoot.appendChild(host);
    }
    return host;
  }

  _teardownVideo() {
    if (this._videoEl) {
      try {
        this._videoEl.pause();
        this._videoEl.removeAttribute("src");
        this._videoEl.load();
      } catch {}
    }
    this._videoUrl = "";
  }

  _mountVideo(videoUrl) {
    const host = this._ensureSamplerHost();
    if (!this._videoEl) {
      const v = document.createElement("video");
      v.id = "garland-sampler-video";
      v.muted = true;
      v.loop = true;
      v.playsInline = true;
      v.autoplay = true;
      v.preload = "auto";
      v.style.cssText = "width:64px;height:64px;display:block;";
      v.addEventListener("loadeddata", () => {
        const p = v.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
      });
      v.addEventListener("error", async () => {
        const origUrl = this._videoUrl;
        if (!origUrl || !this._isSameOrigin(origUrl)) {
          if (origUrl) this._videoErrorUrls.add(origUrl);
          return;
        }
        if (this._videoBlobFallbackTried.has(origUrl)) {
          this._videoErrorUrls.add(origUrl);
          return;
        }
        this._videoBlobFallbackTried.add(origUrl);
        try {
          const resp = await this._fetchBytes(origUrl);
          if (!resp.ok) {
            this._videoErrorUrls.add(origUrl);
            return;
          }
          const blob = await resp.blob();
          const objUrl = URL.createObjectURL(blob);
          this._blobUrls.push(objUrl);
          if (this._videoUrl === origUrl && this._videoEl) {
            this._videoEl.src = objUrl;
            const p = this._videoEl.play();
            if (p && typeof p.catch === "function") p.catch(() => {});
          }
        } catch {
          this._videoErrorUrls.add(origUrl);
        }
      });
      this._videoEl = v;
      if (host) host.appendChild(v);
    } else if (host && this._videoEl.parentNode !== host) {
      host.appendChild(this._videoEl);
    }

    if (this._videoUrl !== videoUrl) {
      this._videoUrl = videoUrl;
      this._videoErrorUrls.delete(videoUrl);
      // Do NOT set crossOrigin for same-origin /api/ URLs (avoids CORS/auth stalls)
      if (this._isSameOrigin(videoUrl)) {
        this._videoEl.removeAttribute("crossorigin");
      } else {
        this._videoEl.crossOrigin = "anonymous";
      }
      this._videoEl.src = videoUrl;
      const p = this._videoEl.play();
      if (p && typeof p.catch === "function") p.catch(() => {});
    }
  }

  _loadImageMedia(previewUrl) {
    if (this._cache.has(previewUrl) || this._loading.has(previewUrl)) return;
    this._loading.add(previewUrl);

    const decodeStaticBlob = async (blob) => {
      const objUrl = URL.createObjectURL(blob);
      try {
        await new Promise((resolve) => {
          const img = new Image();
          img.onload = () => {
            try {
              this._samplerCtx.clearRect(0, 0, SAMPLER_SIZE, SAMPLER_SIZE);
              this._samplerCtx.drawImage(img, 0, 0, SAMPLER_SIZE, SAMPLER_SIZE);
              const copy = new Uint8ClampedArray(
                this._samplerCtx.getImageData(0, 0, SAMPLER_SIZE, SAMPLER_SIZE).data
              );
              this._storeCache(previewUrl, {
                kind: "image",
                frame: { data: copy, size: SAMPLER_SIZE },
                frameCount: 1,
              });
            } catch {
              this._storeCache(previewUrl, { kind: "error", frameCount: 0 });
            }
            resolve();
          };
          img.onerror = () => {
            this._storeCache(previewUrl, { kind: "error", frameCount: 0 });
            resolve();
          };
          img.src = objUrl;
        });
      } finally {
        URL.revokeObjectURL(objUrl);
      }
    };

    const decodeStaticDirect = () =>
      new Promise((resolve) => {
        const img = new Image();
        if (!this._isSameOrigin(previewUrl)) img.crossOrigin = "anonymous";
        img.onload = () => {
          try {
            this._samplerCtx.clearRect(0, 0, SAMPLER_SIZE, SAMPLER_SIZE);
            this._samplerCtx.drawImage(img, 0, 0, SAMPLER_SIZE, SAMPLER_SIZE);
            const copy = new Uint8ClampedArray(
              this._samplerCtx.getImageData(0, 0, SAMPLER_SIZE, SAMPLER_SIZE).data
            );
            this._storeCache(previewUrl, {
              kind: "image",
              frame: { data: copy, size: SAMPLER_SIZE },
              frameCount: 1,
            });
          } catch {
            this._storeCache(previewUrl, { kind: "error", frameCount: 0 });
          }
          resolve();
        };
        img.onerror = () => {
          this._storeCache(previewUrl, { kind: "error", frameCount: 0 });
          resolve();
        };
        img.src = previewUrl;
      });

    (async () => {
      try {
        const resp = await this._fetchBytes(previewUrl);
        if (!resp.ok) {
          await decodeStaticDirect();
          return;
        }
        const buf = await resp.arrayBuffer();
        const bytes = new Uint8Array(buf);
        const isGif = bytes.length >= 6 && bytes[0] === 0x47 && bytes[1] === 0x49 && bytes[2] === 0x46;
        const isWebp =
          bytes.length >= 12 &&
          bytes[0] === 0x52 && bytes[1] === 0x49 && bytes[2] === 0x46 && bytes[3] === 0x46 &&
          bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50;

        if (isGif) {
          const decoded = decodeGifFrames(bytes, { targetSize: SAMPLER_SIZE, maxFrames: 120 });
          if (decoded && decoded.frames.length > 0) {
            this._storeCache(previewUrl, {
              kind: decoded.frames.length > 1 ? "gif" : "image",
              decoded,
              frameCount: decoded.frames.length,
            });
            return;
          }
        }

        if (isWebp && typeof ImageDecoder === "function") {
          let decoder = null;
          try {
            decoder = new ImageDecoder({ data: buf, type: "image/webp" });
            await decoder.tracks.ready;
            const track = decoder.tracks.selectedTrack;
            const maxFrames = Math.min(90, Math.max(1, Number(track?.frameCount) || 90));
            const frames = [];
            const durations = [];
            let totalMs = 0;
            for (let fi = 0; fi < maxFrames; fi++) {
              let result;
              try {
                result = await decoder.decode({ frameIndex: fi });
              } catch {
                break;
              }
              const vf = result.image;
              try {
                this._samplerCtx.clearRect(0, 0, SAMPLER_SIZE, SAMPLER_SIZE);
                this._samplerCtx.drawImage(vf, 0, 0, SAMPLER_SIZE, SAMPLER_SIZE);
                frames.push(
                  new Uint8ClampedArray(
                    this._samplerCtx.getImageData(0, 0, SAMPLER_SIZE, SAMPLER_SIZE).data
                  )
                );
                const dMs = Math.max(30, Math.min(2000, Math.round((Number(vf.duration) || 80000) / 1000)));
                durations.push(dMs);
                totalMs += dMs;
              } finally {
                if (typeof vf.close === "function") vf.close();
              }
            }
            if (frames.length > 0) {
              this._storeCache(previewUrl, {
                kind: frames.length > 1 ? "gif" : "image",
                decoded: { width: SAMPLER_SIZE, height: SAMPLER_SIZE, frames, durations, totalMs: Math.max(1, totalMs) },
                frameCount: frames.length,
              });
              return;
            }
          } catch {
            // Fall through to static Blob decode
          } finally {
            try { decoder?.close(); } catch {}
          }
        }

        const ctype = (resp.headers.get("content-type") || "").split(";", 1)[0].trim();
        await decodeStaticBlob(new Blob([bytes], { type: ctype || "image/png" }));
      } catch {
        this._storeCache(previewUrl, { kind: "error", frameCount: 0 });
      } finally {
        this._loading.delete(previewUrl);
      }
    })();
  }

  ensureMedia(selTpl) {
    const videoUrl = selTpl && isSafeUrl(selTpl.video_url) ? String(selTpl.video_url).trim() : "";
    const previewUrl = selTpl && isSafeUrl(selTpl.preview_url) ? String(selTpl.preview_url).trim() : "";

    if (videoUrl) {
      this._mountVideo(videoUrl);
      return;
    }
    if (this._videoUrl) {
      this._teardownVideo();
    }
    if (previewUrl) {
      this._loadImageMedia(previewUrl);
    }
  }

  getMediaState(selTpl, now) {
    if (!selTpl) {
      return { mode: "procedural", frame: null, frameCount: 0 };
    }
    const videoUrl = isSafeUrl(selTpl.video_url) ? String(selTpl.video_url).trim() : "";
    const previewUrl = isSafeUrl(selTpl.preview_url) ? String(selTpl.preview_url).trim() : "";

    if (videoUrl) {
      if (this._videoErrorUrls.has(videoUrl)) {
        return { mode: "error", frame: null, frameCount: 0 };
      }
      if (this._videoEl && this._videoUrl === videoUrl && this._videoEl.readyState >= 2) {
        try {
          this._samplerCtx.clearRect(0, 0, SAMPLER_SIZE, SAMPLER_SIZE);
          this._samplerCtx.drawImage(this._videoEl, 0, 0, SAMPLER_SIZE, SAMPLER_SIZE);
          return {
            mode: "video",
            frame: {
              data: this._samplerCtx.getImageData(0, 0, SAMPLER_SIZE, SAMPLER_SIZE).data,
              size: SAMPLER_SIZE,
            },
            frameCount: 0,
          };
        } catch {
          return { mode: "error", frame: null, frameCount: 0 };
        }
      }
      return { mode: "loading", frame: null, frameCount: 0 };
    }

    if (previewUrl) {
      if (this._loading.has(previewUrl)) {
        return { mode: "loading", frame: null, frameCount: 0 };
      }
      const entry = this._cache.get(previewUrl);
      if (!entry) {
        return { mode: "loading", frame: null, frameCount: 0 };
      }
      if (entry.kind === "error") {
        return { mode: "error", frame: null, frameCount: 0 };
      }
      if (entry.decoded) {
        const sampled = sampleDecodedGif(entry.decoded, now);
        return {
          mode: entry.kind,
          frame: sampled,
          frameCount: entry.frameCount,
        };
      }
      return {
        mode: "image",
        frame: entry.frame,
        frameCount: entry.frameCount || 1,
      };
    }

    return { mode: "procedural", frame: null, frameCount: 0 };
  }

  draw(canvas, opts) {
    const {
      now,
      startTime,
      previewView,
      device,
      selTpl,
      preset,
      renderStyle,
      fitMode,
      orbitAngle,
      params,
    } = opts;

    const phase = (now - startTime) / 4000.0;
    if (previewView === "square") {
      renderSquarePreview(canvas, preset, params, phase, renderStyle);
      return { mode: "procedural", frame: null, frameCount: 0 };
    }

    if (canvas.width !== 300 || canvas.height !== 300) {
      canvas.width = 300;
      canvas.height = 300;
      canvas.style.imageRendering = "auto";
    }
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    ctx.fillStyle = "#080612";
    ctx.fillRect(0, 0, w, h);

    const rawCoords = device?.layout?.coordinates || [];
    if (!rawCoords.length) {
      ctx.fillStyle = "#7c7296";
      ctx.font = "13px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(
        device?.is_music_dongle ? "Twinkly Music Dongle" : "Нет координат диодов",
        w / 2,
        h / 2
      );
      return { mode: "procedural", frame: null, frameCount: 0 };
    }

    this.ensureMedia(selTpl);
    const mediaState = this.getMediaState(selTpl, now);
    const mapped = mapNormalizedCoords(rawCoords, fitMode);
    const projected = projectGarlandGeometry(rawCoords, w, h, orbitAngle, 22);
    const tau = Math.PI * 2;

    if (mediaState.mode === "loading") {
      const pulse = 0.25 + 0.2 * Math.sin(now * 0.006);
      ctx.fillStyle = `rgba(124,114,150,${pulse.toFixed(2)})`;
      for (let i = 0; i < projected.length; i++) {
        const pt = projected[i];
        const radius = 2.0 + pt.depthNorm * 1.4;
        ctx.beginPath();
        ctx.arc(pt.px, pt.py, radius, 0, tau);
        ctx.fill();
      }
      ctx.fillStyle = "rgba(220,210,245,0.78)";
      ctx.font = "11px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Загрузка кадров эффекта...", w / 2, h - 10);
      return mediaState;
    }

    const useMedia = mediaState.frame !== null;
    for (let i = 0; i < projected.length; i++) {
      const pt = projected[i];
      const m = mapped[i];
      let r = 0, g = 0, b = 0, inBounds = m.inBounds;

      if (useMedia) {
        [r, g, b, inBounds] = sampleMediaPixel(
          mediaState.frame.data,
          mediaState.frame.size,
          m.u,
          m.v,
          m.inBounds
        );
      } else {
        [r, g, b] = computeEffectColor(
          preset,
          i,
          m.u,
          m.v,
          m.w,
          m.inBounds,
          phase,
          params
        );
      }

      const radius = 2.1 + pt.depthNorm * 1.5;
      const sum = r + g + b;

      if (!inBounds) {
        ctx.beginPath();
        ctx.arc(pt.px, pt.py, radius * 0.85, 0, tau);
        ctx.fillStyle = "rgba(50,44,72,0.28)";
        ctx.fill();
        continue;
      }

      if (sum < 24) {
        // Subtle unlit LED socket keeps garland silhouette visible during dark burst frames
        ctx.beginPath();
        ctx.arc(pt.px, pt.py, radius * 0.9, 0, tau);
        ctx.fillStyle = "rgba(85,76,122,0.34)";
        ctx.fill();
        continue;
      }

      if (sum > 95) {
        ctx.beginPath();
        ctx.arc(pt.px, pt.py, radius * 1.85, 0, tau);
        ctx.fillStyle = `rgba(${r},${g},${b},0.26)`;
        ctx.fill();
      }

      ctx.beginPath();
      ctx.arc(pt.px, pt.py, radius, 0, tau);
      ctx.fillStyle = `rgb(${r},${g},${b})`;
      ctx.fill();
    }

    return mediaState;
  }

  destroy() {
    this._teardownVideo();
    if (this._videoEl && this._videoEl.parentNode) {
      this._videoEl.parentNode.removeChild(this._videoEl);
    }
    this._videoEl = null;
    for (const u of this._blobUrls) {
      try { URL.revokeObjectURL(u); } catch {}
    }
    this._blobUrls = [];
    this._cache.clear();
    this._loading.clear();
    this._videoBlobFallbackTried.clear();
    this._videoErrorUrls.clear();
  }
}
