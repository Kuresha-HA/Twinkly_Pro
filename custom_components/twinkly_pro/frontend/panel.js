/**
 * Twinkly Studio Pro v0.8.3 — Embedded Custom Web Panel for Home Assistant
 * Full mobile-app parity: Controls, Music Moods/Drivers, Hardware Timer, Live Real Cloud Gallery
 * (5-column clean grid), Cloud Binary Compiler (/v3/effects/build/inline), GIF/Video Import,
 * 3-Mode Mapping, Disk Cache & Scenes.
 */

import {
  FIT_MODE_LABELS,
  FIT_MODE_SHORT,
  computeEffectColor,
  mapNormalizedCoords,
  renderSquarePreview,
  renderTileFrame,
} from "./effects_engine.js?v=0.8.3";

const _SEC_PER_MIN = 60;
const _MIN_PER_DAY = 1440;

function secToHHMM(sec) {
  if (sec == null || sec < 0) return "00:00";
  const m = Math.floor(sec / _SEC_PER_MIN) % _MIN_PER_DAY;
  const hh = String(Math.floor(m / 60)).padStart(2, "0");
  const mm = String(m % 60).padStart(2, "0");
  return `${hh}:${mm}`;
}

function hhmmToSec(val) {
  const parts = String(val || "00:00").split(":");
  const hh = Math.max(0, Math.min(23, parseInt(parts[0], 10) || 0));
  const mm = Math.max(0, Math.min(59, parseInt(parts[1], 10) || 0));
  return hh * 3600 + mm * 60;
}

class TwinklyProPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._initialized = false;
    this._loading = false;
    this._statusMsg = "";
    this._statusType = "info";

    this._version = "0.8.3";
    this._devices = [];
    this._presets = {};
    this._musicPresets = [];
    this._gallery = [];
    this._packs = [];
    this._tags = [];
    this._favorites = new Set();
    this._scenes = [];
    this._cloudStatus = { authenticated: false, email: "", last_sync: "", cloud_effects_count: 0 };
    this._cacheStats = { entries: 0, devices: 0, total_mb: 0, max_mb: 150 };

    this._selectedEntryId = null;
    this._activeTab = "controls"; // controls | gallery | packs | studio | playlist | devices
    this._controlMode = "effect"; // color | effect | music
    this._devicesSubTab = "devices"; // devices | scenes

    // Gallery filters & state
    this._gallerySubTab = "all"; // all | custom | uploaded | favorites
    this._gallerySearch = "";
    this._gallerySort = "oldest"; // oldest | newest | alpha
    this._galleryTags = new Set();
    this._galleryCompatOnly = false;
    this._packCategory = "all";
    this._activePackId = null;

    // 3-mode mapping fit mode (cover | contain | stretch)
    this._fitMode = "stretch";

    // Studio generator state
    this._genPreset = "rainbow_wave";
    this._genName = "Aurora Custom";
    this._genPrimary = "#ff007f";
    this._genSecondary = "#00e5ff";
    this._genTertiary = "#7c00ff";
    this._genSpeed = 1.0;
    this._genScale = 1.0;
    this._genFps = 24;
    this._genDuration = 6;
    this._previewEffectId = null;
    this._previewRenderStyle = "hd_shader";
    this._previewView = "square"; // "square" | "garland"
    this._orbitAngle = 0.0;
    this._autoRotate = false;
    this._rotateStartTime = performance.now();

    // Playlist draft
    this._playlistDraft = [];
    this._playlistDirty = false;

    // Group builder state
    this._groupMasterId = "";
    this._groupSlaveIds = new Set();
    this._groupCompatMode = false;

    // Quick color picker state
    this._pickColor = "#ff5e3a";
    this._pickWhite = 0;

    // Modals: null | "filters" | "cloud" | "delete_confirm" | "create_scene"
    this._modal = null;
    this._filterDraftTags = new Set();
    this._filterDraftSort = "oldest";
    this._deleteConfirmIncludeGroup = false;
    this._deleteConfirmEntryId = null;

    // Animation scheduler & IntersectionObserver for visible gallery tiles and virtualized videos
    this._animFrameId = null;
    this._startTime = performance.now();
    this._lastTileDraw = 0;
    this._visibleTiles = new Set();
    this._tileObserver = null;
    this._videoObserver = null;
    this._busy = new Set();
    this._searchTimer = null;
    this._garlandSamplerCanvas = document.createElement("canvas");
    this._garlandSamplerCanvas.width = 48;
    this._garlandSamplerCanvas.height = 48;
    this._garlandSamplerCtx = this._garlandSamplerCanvas.getContext("2d", {
      willReadFrequently: true,
    });
    this._garlandVideoEl = null;
    this._garlandVideoSrc = "";
    this._garlandFramesCache = new Map();
    this._garlandLoadingUrls = new Set();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._initialized && hass) {
      this._initialized = true;
      this._renderShell();
      this._fetchState();
      this._startVisualizerLoop();
    }
  }

  connectedCallback() {
    if (this._initialized && !this._animFrameId) {
      this._startVisualizerLoop();
    }
  }

  disconnectedCallback() {
    if (this._animFrameId) {
      cancelAnimationFrame(this._animFrameId);
      this._animFrameId = null;
    }
    if (this._tileObserver) {
      this._tileObserver.disconnect();
      this._tileObserver = null;
    }
    if (this._searchTimer) {
      clearTimeout(this._searchTimer);
      this._searchTimer = null;
    }
    if (this._videoObserver) {
      this._videoObserver.disconnect();
      this._videoObserver = null;
    }
    this.shadowRoot?.querySelectorAll("video[data-video-src]").forEach((v) => {
      try { v.pause(); v.removeAttribute("src"); v.load(); } catch {}
    });
    if (this._garlandVideoEl) {
      try { this._garlandVideoEl.pause(); this._garlandVideoEl.removeAttribute("src"); this._garlandVideoEl.load(); } catch {}
      this._garlandVideoEl = null;
      this._garlandVideoSrc = "";
    }
    this._garlandFramesCache.clear();
    this._garlandLoadingUrls.clear();
  }

  get _currentDevice() {
    if (!this._devices.length) return null;
    return (
      this._devices.find((d) => d.entry_id === this._selectedEntryId) ||
      this._devices[0]
    );
  }

  _esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  _safeColor(val, fallback = "#ff007f") {
    return /^#[0-9a-fA-F]{6}$/.test(String(val || "")) ? String(val) : fallback;
  }

  _safeUrl(val) {
    const s = String(val || "").trim();
    if (
      /^https?:\/\//i.test(s) ||
      s.startsWith("/api/twinkly_pro/media/") ||
      s.startsWith("/twinkly_pro_media/")
    ) {
      return s;
    }
    return "";
  }

  _setBusy(key, isBusy, selectors = []) {
    if (isBusy) this._busy.add(key);
    else this._busy.delete(key);
    const root = this.shadowRoot;
    if (!root) return;
    selectors.forEach((sel) => {
      const el = root.querySelector(sel);
      if (el) el.disabled = isBusy;
    });
  }

  _safeGradient(val) {
    const s = String(val || "").trim();
    if (/^linear-gradient\([a-zA-Z0-9#%,.\s-]+\)$/.test(s)) return s;
    return "linear-gradient(135deg,#6366f1,#ec4899)";
  }

  _updateStatus(msg, type = "info") {
    this._statusMsg = msg;
    this._statusType = type;
    const badge = this.shadowRoot?.querySelector("#status-pill");
    if (badge) {
      badge.textContent = msg;
      badge.className = `status-pill status-${type}`;
    }
  }

  _replaceDevice(updated) {
    if (!updated) return;
    const idx = this._devices.findIndex((d) => d.entry_id === updated.entry_id);
    if (idx >= 0) this._devices[idx] = updated;
  }

  _syncDraftFromDevice(dev) {
    if (!dev) return;
    if (dev.playlist) {
      this._playlistDraft = (dev.playlist.entries || []).map((e) => ({
        unique_id: e.unique_id,
        duration: e.duration || 30,
        name: e.name || "Effect",
      }));
      this._playlistDirty = false;
    }
    if (dev.mode === "color") this._controlMode = "color";
    else if (dev.mode === "music" || dev.is_music_dongle) this._controlMode = "music";
    else this._controlMode = "effect";

    if (dev.color) {
      const r = Number(dev.color.red ?? 255).toString(16).padStart(2, "0");
      const g = Number(dev.color.green ?? 94).toString(16).padStart(2, "0");
      const b = Number(dev.color.blue ?? 58).toString(16).padStart(2, "0");
      this._pickColor = `#${r}${g}${b}`;
      this._pickWhite = Number(dev.color.white ?? 0);
    }
  }

  // ---------------------------------------------------------------------------
  // WebSocket API calls
  // ---------------------------------------------------------------------------

  async _fetchState() {
    if (!this._hass) return;
    this._loading = true;
    this._updateStatus("Загрузка Twinkly Studio...", "info");
    try {
      const res = await this._hass.callWS({ type: "twinkly_pro/get_state" });
      this._version = res.version || "0.9.1";
      this._devices = res.devices || [];
      this._presets = res.presets || {};
      this._musicPresets = res.music_presets || [];
      this._gallery = res.gallery || [];
      this._packs = res.packs || [];
      this._tags = res.tags || [];
      this._favorites = new Set(res.favorites || []);
      this._scenes = res.scenes || [];
      this._cloudStatus = res.cloud_status || this._cloudStatus;
      this._cacheStats = res.cache_stats || this._cacheStats;

      if (this._devices.length && !this._selectedEntryId) {
        this._selectedEntryId = this._devices[0].entry_id;
        this._syncDraftFromDevice(this._devices[0]);
      } else if (this._currentDevice && !this._playlistDirty) {
        this._syncDraftFromDevice(this._currentDevice);
      }
      if (!this._groupMasterId && this._devices.length) {
        const firstLed = this._devices.find((d) => !d.is_music_dongle) || this._devices[0];
        this._groupMasterId = firstLed.entry_id;
      }

      this._loading = false;
      this._updateStatus(`Готово • v${this._version}`, "ok");
      this._renderContent();
    } catch (err) {
      this._loading = false;
      this._updateStatus(`Ошибка связи: ${err.message || err}`, "error");
      this._renderContent();
    }
  }

  async _callControl(action, payload = {}, entryIdOverride = null) {
    const dev = entryIdOverride
      ? this._devices.find((d) => d.entry_id === entryIdOverride)
      : this._currentDevice;
    if (!dev || !this._hass) return;
    this._updateStatus(`Выполнение: ${action}...`, "info");
    try {
      const res = await this._hass.callWS({
        type: "twinkly_pro/control_device",
        entry_id: dev.entry_id,
        action,
        payload,
      });
      if (res?.devices) this._devices = res.devices;
      else if (res?.device) this._replaceDevice(res.device);
      this._updateStatus("Команда выполнена", "ok");
      this._renderContent();
    } catch (err) {
      this._updateStatus(`Ошибка: ${err.message || err}`, "error");
    }
  }

  async _applyStudioEffect(targetMode, override = null) {
    const dev = this._currentDevice;
    if (!dev || !this._hass) return;
    const preset = override?.preset || this._genPreset;
    const name = override?.name || this._genName || "Studio Effect";
    const fps = Number(override?.fps ?? this._genFps);
    const duration = Number(override?.duration ?? this._genDuration);
    const fitMode = override?.fit_mode || this._fitMode;
    const effectId = override?.id || null;
    const params = override?.params || {
      primary_color: this._genPrimary,
      secondary_color: this._genSecondary,
      tertiary_color: this._genTertiary,
      speed: Number(this._genSpeed),
      scale: Number(this._genScale),
      fit_mode: fitMode,
    };

    const busyKey = targetMode === "upload" ? "upload" : "rt";
    if (this._busy.has(busyKey)) return;
    const busySels = targetMode === "upload" ? ["#btn-preview-upload", "#btn-upload-movie"] : ["#btn-preview-rt", "#btn-start-rt"];
    this._setBusy(busyKey, true, busySels);
    this._updateStatus(
      targetMode === "rt"
        ? `Запуск Live UDP (${FIT_MODE_SHORT[fitMode]})...`
        : `Загрузка «${name}» (${FIT_MODE_SHORT[fitMode]})...`,
      "info"
    );
    try {
      const res = await this._hass.callWS({
        type: "twinkly_pro/apply_effect",
        entry_id: dev.entry_id,
        target_mode: targetMode,
        preset,
        name: String(name).slice(0, 32),
        fps,
        duration,
        fit_mode: fitMode,
        effect_id: effectId,
        params,
      });
      if (res?.device) this._replaceDevice(res.device);
      if (res?.cache_stats) this._cacheStats = res.cache_stats;
      this._updateStatus(
        targetMode === "rt"
          ? `Live UDP поток активен (${FIT_MODE_SHORT[fitMode]})`
          : `Эффект «${name}» загружен в память!`,
        "ok"
      );
      this._renderContent();
    } catch (err) {
      this._updateStatus(`Ошибка: ${err.message || err}`, "error");
    } finally {
      this._setBusy(busyKey, false, busySels);
    }
  }

  async _precompileEffects(effectIds = null, entryIds = null) {
    if (!this._hass || this._busy.has("precompile")) return;
    const busySels = ["#btn-precompile-all", "#btn-preview-cache"];
    this._setBusy("precompile", true, busySels);
    this._updateStatus("Предкомпиляция эффектов в кэш (3 режима маппинга)...", "info");
    try {
      const msg = { type: "twinkly_pro/precompile_effects" };
      if (effectIds && effectIds.length) msg.effect_ids = effectIds;
      if (entryIds && entryIds.length) msg.entry_ids = entryIds;
      const res = await this._hass.callWS(msg);
      if (res?.devices) this._devices = res.devices;
      if (res?.cache_stats) this._cacheStats = res.cache_stats;
      this._updateStatus(
        `Кэш готов: ${res.compiled_variants || 0} вариантов (${this._cacheStats.total_mb || 0} МБ)`,
        "ok"
      );
      this._renderContent();
    } catch (err) {
      this._updateStatus(`Ошибка кэширования: ${err.message || err}`, "error");
    } finally {
      this._setBusy("precompile", false, busySels);
    }
  }

  async _runCloudSync(email = "", password = "", precompile = false) {
    if (!this._hass || this._busy.has("cloud_sync")) return;
    const busySels = ["#btn-cld-refresh", "#btn-cld-login"];
    this._setBusy("cloud_sync", true, busySels);
    this._updateStatus("Синхронизация каталога с облаком Twinkly...", "info");
    try {
      const res = await this._hass.callWS({
        type: "twinkly_pro/cloud_sync",
        email,
        password,
        precompile,
      });
      if (res?.cloud_status) this._cloudStatus = res.cloud_status;
      if (res?.gallery) this._gallery = res.gallery;
      if (res?.packs) this._packs = res.packs;
      if (res?.tags) this._tags = res.tags;
      if (res?.cache_stats) this._cacheStats = res.cache_stats;
      this._modal = null;
      const s = res?.summary || {};
      this._updateStatus(
        s.message ||
          `Облако синхронизировано (эффектов: ${s.cloud_effects_count || 0}, наборов: ${s.cloud_packs_count || 0}, превью: ${s.cached_previews || 0})`,
        s.authenticated ? "ok" : "info"
      );
      this._renderContent();
    } catch (err) {
      this._updateStatus(`Ошибка облака: ${err.message || err}`, "error");
    } finally {
      this._setBusy("cloud_sync", false, busySels);
    }
  }

  async _studioDataAction(action, payload = {}) {
    if (!this._hass) return;
    try {
      const res = await this._hass.callWS({
        type: "twinkly_pro/studio_data",
        action,
        payload,
      });
      if (res?.favorites) this._favorites = new Set(res.favorites);
      if (res?.gallery) this._gallery = res.gallery;
      if (res?.scenes) this._scenes = res.scenes;
      if (res?.devices) this._devices = res.devices;
      if (res?.cache_stats) this._cacheStats = res.cache_stats;
      if (action === "save_scene") {
        this._modal = null;
        this._updateStatus("Сцена сохранена", "ok");
      } else if (action === "apply_scene" || action === "apply_preset_scene") {
        this._updateStatus(`Сцена применена (устр.: ${res?.applied ?? 0})`, "ok");
      } else if (action === "save_custom_effect") {
        this._updateStatus("Сохранено в «Мои эффекты»", "ok");
      } else if (action === "clear_cache") {
        this._updateStatus(`Кэш очищен (удалено: ${res?.cleared ?? 0})`, "ok");
      }
      this._renderContent();
    } catch (err) {
      this._updateStatus(`Ошибка: ${err.message || err}`, "error");
    }
  }

  async _importMediaFile(file, name, fps = 15) {
    if (!this._hass || !file) return;
    if (file.size > 6 * 1024 * 1024) {
      this._updateStatus("Файл слишком большой (макс. 6 МБ)", "error");
      return;
    }
    this._updateStatus(`Импорт «${name}» и компиляция 3 режимов...`, "info");
    try {
      const dataUrl = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("Ошибка чтения файла"));
        reader.readAsDataURL(file);
      });

      const gridSize = 20;
      const sampleCanvas = document.createElement("canvas");
      sampleCanvas.width = gridSize;
      sampleCanvas.height = gridSize;
      const sctx = sampleCanvas.getContext("2d");
      const grabFrame = (source) => {
        sctx.clearRect(0, 0, gridSize, gridSize);
        sctx.drawImage(source, 0, 0, gridSize, gridSize);
        const img = sctx.getImageData(0, 0, gridSize, gridSize).data;
        const rows = [];
        let p = 0;
        for (let y = 0; y < gridSize; y++) {
          const row = [];
          for (let x = 0; x < gridSize; x++) {
            row.push([img[p], img[p + 1], img[p + 2]]);
            p += 4;
          }
          rows.push(row);
        }
        return rows;
      };

      const framesGrid = [];
      if (file.type.startsWith("video/")) {
        const video = document.createElement("video");
        video.muted = true;
        video.playsInline = true;
        video.src = dataUrl;
        await new Promise((resolve, reject) => {
          video.onloadedmetadata = resolve;
          video.onerror = () => reject(new Error("Не удалось декодировать видео"));
        });
        const dur = Math.min(4.0, Math.max(0.5, video.duration || 2.0));
        const count = Math.min(36, Math.max(6, Math.round(dur * Math.min(fps, 12))));
        for (let i = 0; i < count; i++) {
          video.currentTime = (i / Math.max(1, count - 1)) * dur;
          await new Promise((resolve) => { video.onseeked = resolve; });
          framesGrid.push(grabFrame(video));
        }
      } else {
        const imgEl = new Image();
        imgEl.src = dataUrl;
        await new Promise((resolve, reject) => {
          imgEl.onload = resolve;
          imgEl.onerror = () => reject(new Error("Не удалось прочитать изображение"));
        });
        const frame = grabFrame(imgEl);
        for (let i = 0; i < 10; i++) framesGrid.push(frame);
      }

      const res = await this._hass.callWS({
        type: "twinkly_pro/import_media",
        name,
        media_data_url: dataUrl,
        frames_grid: framesGrid,
        fps,
        tags: ["Pixelart"],
        render_style: file.type.startsWith("video/") ? "hd_shader" : "pixel_matrix",
      });
      if (res?.gallery) this._gallery = res.gallery;
      if (res?.devices) this._devices = res.devices;
      if (res?.cache_stats) this._cacheStats = res.cache_stats;
      this._modal = null;
      this._updateStatus(`Импортировано «${name}» (вариантов в кэше: ${res?.compiled_variants || 0})`, "ok");
      this._renderContent();
    } catch (err) {
      this._updateStatus(`Ошибка импорта: ${err.message || err}`, "error");
    }
  }

  async _savePlaylist() {
    const dev = this._currentDevice;
    if (!dev || !this._hass) return;
    this._updateStatus("Сохранение плейлиста...", "info");
    try {
      const res = await this._hass.callWS({
        type: "twinkly_pro/save_playlist",
        entry_id: dev.entry_id,
        entries: this._playlistDraft.map((item) => ({
          unique_id: item.unique_id,
          duration: Number(item.duration) || 30,
        })),
        activate: true,
      });
      if (res?.device) {
        this._replaceDevice(res.device);
        this._syncDraftFromDevice(res.device);
      }
      this._updateStatus("Плейлист сохранён и запущен!", "ok");
      this._renderContent();
    } catch (err) {
      this._updateStatus(`Ошибка плейлиста: ${err.message || err}`, "error");
    }
  }

  async _configureGroup(disband = false) {
    if (!this._hass || !this._groupMasterId) return;
    const slaveIds = disband ? [] : Array.from(this._groupSlaveIds);
    this._updateStatus(disband ? "Роспуск группы..." : "Создание синхрогруппы...", "info");
    try {
      const res = await this._hass.callWS({
        type: "twinkly_pro/configure_group",
        master_entry_id: this._groupMasterId,
        slave_entry_ids: slaveIds,
        compat_mode: this._groupCompatMode ? 1 : 0,
      });
      if (res?.devices) this._devices = res.devices;
      this._updateStatus(
        disband ? "Группа расформирована" : "Синхрогруппа настроена!",
        "ok"
      );
      this._renderContent();
    } catch (err) {
      this._updateStatus(`Ошибка группы: ${err.message || err}`, "error");
    }
  }

  // ---------------------------------------------------------------------------
  // Real-Time 3D Preview + IntersectionObserver Tile Animation Loop
  // ---------------------------------------------------------------------------

  _startVisualizerLoop() {
    const step = (now) => {
      this._drawLedCanvas(now);
      // Throttle gallery preview tiles to ~24 FPS (ImageData is very fast and seamless)
      if (this._visibleTiles.size > 0 && now - this._lastTileDraw >= 42) {
        this._lastTileDraw = now;
        const phase = (now - this._startTime) / 4000.0;
        for (const canvas of this._visibleTiles) {
          if (!canvas.isConnected) {
            this._visibleTiles.delete(canvas);
            continue;
          }
          const preset = canvas.getAttribute("data-tile-preset") || "rainbow_wave";
          const rstyle = canvas.getAttribute("data-tile-style") || "";
          let params = {};
          const rawP = canvas.getAttribute("data-tile-params");
          if (rawP) {
            try { params = JSON.parse(rawP); } catch { params = {}; }
          }
          renderTileFrame(canvas, preset, params, phase, 0, rstyle);
        }
      }
      this._animFrameId = requestAnimationFrame(step);
    };
    this._animFrameId = requestAnimationFrame(step);
  }

  _attachTileObserver() {
    if (this._tileObserver) {
      this._tileObserver.disconnect();
      this._tileObserver = null;
    }
    if (this._searchTimer) {
      clearTimeout(this._searchTimer);
      this._searchTimer = null;
    }
    if (this._videoObserver) {
      this._videoObserver.disconnect();
      this._videoObserver = null;
    }
    this._visibleTiles.clear();

    const tiles = this.shadowRoot?.querySelectorAll("canvas[data-tile-preset]") || [];
    if (tiles.length) {
      if (typeof IntersectionObserver !== "function") {
        tiles.forEach((c) => this._visibleTiles.add(c));
      } else {
        this._tileObserver = new IntersectionObserver(
          (entries) => {
            for (const entry of entries) {
              if (entry.isIntersecting) this._visibleTiles.add(entry.target);
              else this._visibleTiles.delete(entry.target);
            }
          },
          { threshold: 0.05 }
        );
        tiles.forEach((c) => this._tileObserver.observe(c));
      }
    }

    // Virtualize <video> tiles so Chromium/Safari never exhaust WebMediaPlayer decoder slots
    const videos = this.shadowRoot?.querySelectorAll("video[data-video-src]") || [];
    if (videos.length) {
      const mountVideo = (vid) => {
        const src = vid.dataset.videoSrc;
        if (!src) return;
        if (vid.getAttribute("src") !== src) {
          vid.src = src;
        }
        const p = vid.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
      };
      const unmountVideo = (vid) => {
        try {
          vid.pause();
          if (vid.hasAttribute("src")) {
            vid.removeAttribute("src");
            vid.load();
          }
        } catch {}
      };
      if (typeof IntersectionObserver !== "function") {
        videos.forEach((v, idx) => {
          if (idx < 12) mountVideo(v);
        });
      } else {
        this._videoObserver = new IntersectionObserver(
          (entries) => {
            for (const entry of entries) {
              const vid = entry.target;
              if (entry.isIntersecting) mountVideo(vid);
              else unmountVideo(vid);
            }
          },
          { rootMargin: "240px 0px", threshold: 0.01 }
        );
        videos.forEach((v) => this._videoObserver.observe(v));
      }
    }

    // Graceful fallback: replace any broken <img> / <video> (tiles, packs, and main preview) with a live <canvas>
    const mediaEls = this.shadowRoot?.querySelectorAll(
      ".eff-preview-wrap img[data-fb-preset], .eff-preview-wrap video[data-fb-preset], .pack-thumbs img[data-fb-preset], .pack-thumbs video[data-fb-preset]"
    ) || [];
    mediaEls.forEach((el) => {
      if (el.dataset.fbBound) return;
      el.dataset.fbBound = "1";
      el.addEventListener("error", () => {
        if (!el.parentNode) return;
        const c = document.createElement("canvas");
        c.width = 88;
        c.height = 88;
        c.setAttribute("data-tile-preset", el.dataset.fbPreset || "rainbow_wave");
        c.setAttribute("data-tile-style", el.dataset.fbStyle || "");
        c.setAttribute("data-tile-params", el.dataset.fbParams || "{}");
        el.replaceWith(c);
        if (this._tileObserver) this._tileObserver.observe(c);
        else this._visibleTiles.add(c);
      }, { once: true });
    });

    const mainMedia = this.shadowRoot?.querySelector(".preview-media-box video, .preview-media-box img");
    if (mainMedia && !mainMedia.dataset.fbBound) {
      mainMedia.dataset.fbBound = "1";
      mainMedia.addEventListener("error", () => {
        const box = mainMedia.closest(".preview-media-box");
        if (!box) return;
        const c = document.createElement("canvas");
        c.id = "led-preview-canvas";
        c.width = 160;
        c.height = 160;
        box.replaceWith(c);
      }, { once: true });
    }
  }

  _ensureGarlandMediaSampler(selTpl) {
    const safeV = selTpl ? this._safeUrl(selTpl.video_url) : "";
    const safeP = selTpl ? this._safeUrl(selTpl.preview_url) : "";

    if (safeV) {
      if (!this._garlandVideoEl) {
        const v = document.createElement("video");
        v.muted = true;
        v.loop = true;
        v.playsInline = true;
        v.crossOrigin = "anonymous";
        this._garlandVideoEl = v;
      }
      if (this._garlandVideoSrc !== safeV) {
        this._garlandVideoSrc = safeV;
        this._garlandVideoEl.src = safeV;
        const p = this._garlandVideoEl.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
      }
      return;
    }

    if (this._garlandVideoEl && this._garlandVideoSrc) {
      try {
        this._garlandVideoEl.pause();
        this._garlandVideoEl.removeAttribute("src");
        this._garlandVideoEl.load();
      } catch {}
      this._garlandVideoSrc = "";
    }

    if (!safeP || this._garlandFramesCache.has(safeP) || this._garlandLoadingUrls.has(safeP)) {
      return;
    }

    this._garlandLoadingUrls.add(safeP);
    const size = 48;
    const storeCache = (entry) => {
      if (this._garlandFramesCache.size >= 12) {
        const oldestKey = this._garlandFramesCache.keys().next().value;
        if (oldestKey !== undefined) this._garlandFramesCache.delete(oldestKey);
      }
      this._garlandFramesCache.set(safeP, entry);
    };
    const loadStaticFallback = () =>
      new Promise((resolve) => {
        const img = new Image();
        img.crossOrigin = "anonymous";
        img.onload = () => {
          try {
            this._garlandSamplerCtx.clearRect(0, 0, size, size);
            this._garlandSamplerCtx.drawImage(img, 0, 0, size, size);
            const copy = new Uint8ClampedArray(
              this._garlandSamplerCtx.getImageData(0, 0, size, size).data
            );
            storeCache({ frames: [copy], durations: [1000], totalMs: 1000, size });
          } catch {}
          resolve();
        };
        img.onerror = () => resolve();
        img.src = safeP;
      });

    (async () => {
      try {
        const resp = await fetch(safeP, { credentials: "same-origin" });
        if (!resp.ok) {
          await loadStaticFallback();
          return;
        }
        const ctype = (resp.headers.get("content-type") || "").split(";", 1)[0].trim().toLowerCase();
        const isAnim = ctype === "image/gif" || ctype === "image/webp" || /\.(gif|webp)(\?|$)/i.test(safeP);
        if (typeof ImageDecoder === "function" && isAnim) {
          const buf = await resp.arrayBuffer();
          const mimeType = ctype.startsWith("image/") ? ctype : (/\.webp(\?|$)/i.test(safeP) ? "image/webp" : "image/gif");
          const decoder = new ImageDecoder({ data: buf, type: mimeType });
          try {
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
                this._garlandSamplerCtx.clearRect(0, 0, size, size);
                this._garlandSamplerCtx.drawImage(vf, 0, 0, size, size);
                frames.push(
                  new Uint8ClampedArray(
                    this._garlandSamplerCtx.getImageData(0, 0, size, size).data
                  )
                );
                const durMs = Math.max(30, Math.min(1000, Math.round((Number(vf.duration) || 80000) / 1000)));
                durations.push(durMs);
                totalMs += durMs;
              } finally {
                if (typeof vf.close === "function") vf.close();
              }
            }
            if (frames.length > 0) {
              storeCache({ frames, durations, totalMs: Math.max(1, totalMs), size });
              return;
            }
          } finally {
            try { decoder.close(); } catch {}
          }
        }
        await loadStaticFallback();
      } catch {
        await loadStaticFallback();
      } finally {
        this._garlandLoadingUrls.delete(safeP);
      }
    })();
  }

  _sampleGarlandMedia(selTpl, now) {
    if (!selTpl || !this._garlandSamplerCtx) return null;
    const safeV = this._safeUrl(selTpl.video_url);
    const safeP = this._safeUrl(selTpl.preview_url);
    const size = 48;

    if (safeV && this._garlandVideoEl && this._garlandVideoEl.readyState >= 2) {
      try {
        this._garlandSamplerCtx.clearRect(0, 0, size, size);
        this._garlandSamplerCtx.drawImage(this._garlandVideoEl, 0, 0, size, size);
        return {
          data: this._garlandSamplerCtx.getImageData(0, 0, size, size).data,
          size,
        };
      } catch {
        return null;
      }
    }

    if (safeP) {
      const entry = this._garlandFramesCache.get(safeP);
      if (entry && entry.frames.length) {
        let fIdx = 0;
        if (entry.frames.length > 1 && entry.totalMs > 0) {
          let tMs = ((now % entry.totalMs) + entry.totalMs) % entry.totalMs;
          for (let i = 0; i < entry.durations.length; i++) {
            tMs -= entry.durations[i];
            if (tMs < 0) {
              fIdx = i;
              break;
            }
          }
        }
        return { data: entry.frames[fIdx], size: entry.size };
      }
    }
    return null;
  }

  _drawLedCanvas(now) {
    const canvas = this.shadowRoot?.querySelector("#led-preview-canvas");
    if (!canvas) return;

    const phase = (now - this._startTime) / 4000.0;
    const params = {
      speed: Number(this._genSpeed) || 1.0,
      scale: Number(this._genScale) || 1.0,
      primary_color: this._genPrimary,
      secondary_color: this._genSecondary,
      tertiary_color: this._genTertiary,
    };

    if (this._previewView === "square") {
      renderSquarePreview(canvas, this._genPreset, params, phase, this._previewRenderStyle);
      return;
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

    const dev = this._currentDevice;
    const rawCoords = dev?.layout?.coordinates || [];
    if (!rawCoords.length) {
      ctx.fillStyle = "#7c7296";
      ctx.font = "13px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(dev?.is_music_dongle ? "Twinkly Music Dongle" : "Нет координат диодов", w / 2, h / 2);
      return;
    }

    const selTpl = this._previewEffectId
      ? this._gallery.find((g) => g.id === this._previewEffectId)
      : null;
    this._ensureGarlandMediaSampler(selTpl);
    const media = selTpl ? this._sampleGarlandMedia(selTpl, now) : null;

    if (this._autoRotate) {
      this._orbitAngle = ((now - this._rotateStartTime) * 0.00045) % (Math.PI * 2);
    }

    const mapped = mapNormalizedCoords(rawCoords, this._fitMode);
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
    const spanX = maxX - minX || 1;
    const spanY = maxY - minY || 1;
    const spanZ = maxZ - minZ;
    const midX = (minX + maxX) / 2;
    const midY = (minY + maxY) / 2;
    const midZ = (minZ + maxZ) / 2;
    const cosA = Math.cos(this._orbitAngle);
    const sinA = Math.sin(this._orbitAngle);
    const pad = 22;
    const drawW = w - pad * 2;
    const maxSpan = Math.max(spanX, spanY, 1e-6);
    const scale = drawW / maxSpan;

    for (let i = 0; i < rawCoords.length; i++) {
      const c = rawCoords[i];
      const m = mapped[i];
      const dx = c.x - midX;
      const dz = c.z - midZ;
      const rx = dx * cosA - dz * sinA;
      const rz = dx * sinA + dz * cosA;
      const px = w / 2 + rx * scale;
      const py = h / 2 - (c.y - midY) * scale;
      let r, g, b;
      if (media) {
        if (!m.inBounds) {
          r = 10; g = 8; b = 22;
        } else {
          const gx = Math.max(0, Math.min(media.size - 1, Math.round(m.u * (media.size - 1))));
          const gy = Math.max(0, Math.min(media.size - 1, Math.round((1.0 - m.v) * (media.size - 1))));
          const idx = (gy * media.size + gx) * 4;
          r = media.data[idx];
          g = media.data[idx + 1];
          b = media.data[idx + 2];
        }
      } else {
        [r, g, b] = computeEffectColor(this._genPreset, i, m.u, m.v, m.w, m.inBounds, phase, params);
      }
      const depthNorm = spanZ > 1e-4 ? Math.max(0, Math.min(1, rz / spanZ + 0.5)) : 0.5;
      const radius = 2.2 + depthNorm * 1.6;

      ctx.beginPath();
      ctx.arc(px, py, radius, 0, Math.PI * 2);
      ctx.fillStyle = `rgb(${r},${g},${b})`;
      ctx.fill();
    }
  }

  // ---------------------------------------------------------------------------
  // Filtered Gallery helpers
  // ---------------------------------------------------------------------------

  _getFilteredGallery() {
    const dev = this._currentDevice;
    const search = this._gallerySearch.trim().toLowerCase();
    const isMatrix = Boolean(dev?.capabilities?.is_matrix_tiles);
    const uploadedNames = new Set((dev?.movies?.items || []).map((m) => String(m.name || "").toLowerCase()));
    const cachedMap = dev?.cached_effects || {};

    let items = this._gallery.filter((item) => {
      if (this._gallerySubTab === "custom" && item.source !== "custom" && !item.is_user_custom) return false;
      if (this._gallerySubTab === "favorites" && !this._favorites.has(item.id)) return false;
      if (this._gallerySubTab === "uploaded") {
        const isUp =
          uploadedNames.has(String(item.name || "").toLowerCase()) ||
          Boolean(cachedMap[item.id]?.length) ||
          item.cloud_section === "downloaded";
        if (!isUp) return false;
      }
      if (search && !String(item.name || "").toLowerCase().includes(search) && !String(item.description || "").toLowerCase().includes(search)) {
        return false;
      }
      if (this._galleryTags.size > 0) {
        const itemTags = new Set(item.tags || []);
        let hit = false;
        for (const t of this._galleryTags) {
          if (itemTags.has(t)) { hit = true; break; }
        }
        if (!hit) return false;
      }
      if (this._galleryCompatOnly && dev) {
        const compat = item.compatibility || ["all"];
        if (!compat.includes("all")) {
          if (isMatrix && !compat.includes("matrix")) return false;
          if (!isMatrix && compat.length === 1 && compat[0] === "matrix") return false;
        }
      }
      return true;
    });

    items = [...items];
    if (this._gallerySort === "alpha") {
      items.sort((a, b) => String(a.name || "").localeCompare(String(b.name || "")));
    } else if (this._gallerySort === "newest") {
      items.sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")));
    } else {
      items.sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));
    }
    return items;
  }

  _tileParamsAttr(item) {
    return this._esc(JSON.stringify(item?.params || {}));
  }

  _cacheBadgeHtml(dev, effectId) {
    const modes = dev?.cached_effects?.[effectId] || [];
    if (!modes.length) return "";
    return `<span class="badge badge-cache">⚡ ${modes.length}/3</span>`;
  }

  _renderFitSelector(compact = false) {
    return `
      <div class="seg-control ${compact ? "seg-sm" : ""}" role="group" aria-label="Режим маппинга">
        ${["cover", "contain", "stretch"]
          .map(
            (m) => `
          <button class="seg-btn ${this._fitMode === m ? "active" : ""}" data-fit-mode="${m}" title="${this._esc(FIT_MODE_LABELS[m])}">
            ${this._esc(FIT_MODE_SHORT[m])}
          </button>
        `
          )
          .join("")}
      </div>
    `;
  }

  // ---------------------------------------------------------------------------
  // Shell & Styles (Dark Twinkly-app inspired UI)
  // ---------------------------------------------------------------------------

  _renderShell() {
    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
          min-height: 100vh;
          background: #0d0a1a;
          color: #f8fafc;
          font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
          box-sizing: border-box;
        }
        * { box-sizing: border-box; }
        .studio-wrap { max-width: 1460px; margin: 0 auto; padding: 18px 22px 56px; }
        .top-bar {
          display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
          gap: 14px; padding-bottom: 16px; border-bottom: 1px solid #28203f; margin-bottom: 18px;
        }
        .brand { display: flex; align-items: center; gap: 12px; }
        .brand-logo {
          width: 40px; height: 40px; border-radius: 12px;
          background: linear-gradient(135deg, #ff5e3a, #8b5cf6, #06b6d4);
          display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 20px;
        }
        .brand h1 { margin: 0; font-size: 21px; font-weight: 700; letter-spacing: -0.02em; }
        .brand p { margin: 2px 0 0; font-size: 12px; color: #9c92b8; }
        .status-pill {
          padding: 6px 14px; border-radius: 999px; font-size: 12px; font-weight: 600;
          background: #1c1630; color: #d8d0ec; border: 1px solid #30264c;
        }
        .status-ok { background: rgba(16,185,129,0.16); color: #34d399; border-color: rgba(16,185,129,0.35); }
        .status-error { background: rgba(239,68,68,0.18); color: #fca5a5; border-color: rgba(239,68,68,0.4); }
        .status-info { background: rgba(56,189,248,0.16); color: #7dd3fc; border-color: rgba(56,189,248,0.35); }

        .main-grid { display: grid; grid-template-columns: 330px 1fr; gap: 20px; align-items: start; }
        @media (max-width: 980px) { .main-grid { grid-template-columns: 1fr; } }

        .card {
          background: #181329; border: 1px solid #2b2244; border-radius: 18px;
          padding: 16px 18px; margin-bottom: 16px;
        }
        .card-title {
          font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em;
          color: #a99ec4; margin: 0 0 12px; display: flex; justify-content: space-between;
          align-items: center; gap: 8px; flex-wrap: wrap;
        }
        .device-list { display: flex; flex-direction: column; gap: 8px; }
        .device-item {
          padding: 11px 12px; border-radius: 14px; background: #100c1e; border: 1px solid #28203f;
          cursor: pointer; transition: border-color 0.15s, background 0.15s;
        }
        .device-item.active { border-color: #ff5e3a; background: rgba(255,94,58,0.09); }
        .device-item-header { display: flex; justify-content: space-between; align-items: center; font-weight: 600; font-size: 14px; gap: 6px; }
        .device-meta { font-size: 11.5px; color: #9c92b8; margin-top: 5px; display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
        .dot-on { width: 8px; height: 8px; border-radius: 50%; background: #22c55e; display: inline-block; }
        .dot-off { width: 8px; height: 8px; border-radius: 50%; background: #ef4444; display: inline-block; }

        .badge { padding: 2px 7px; border-radius: 6px; font-size: 10.5px; font-weight: 600; background: #2a2142; color: #dfd8f3; }
        .badge-master { background: #7c3aed; color: #fff; }
        .badge-slave { background: #0284c7; color: #fff; }
        .badge-rt { background: #ec4899; color: #fff; }
        .badge-cloud { background: #0ea5e9; color: #fff; }
        .badge-cache { background: rgba(16,185,129,0.22); color: #6ee7b7; border: 1px solid rgba(16,185,129,0.35); }
        .badge-custom { background: rgba(245,158,11,0.22); color: #fcd34d; }

        #led-preview-canvas { width: 100%; aspect-ratio: 1 / 1; height: auto; border-radius: 14px; border: 1px solid #2b2244; display: block; }
        .preview-media-box { width: 100%; aspect-ratio: 1 / 1; border-radius: 14px; border: 1px solid #2b2244; overflow: hidden; background: #06040e; }
        .preview-media-box img, .preview-media-box video { width: 100%; height: 100%; display: block; }

        .tabs { display: flex; gap: 7px; margin-bottom: 16px; flex-wrap: wrap; }
        .tab-btn {
          padding: 9px 15px; border-radius: 999px; border: 1px solid #2f254a;
          background: #181329; color: #cec4e6; font-weight: 600; font-size: 13px; cursor: pointer;
        }
        .tab-btn.active {
          background: linear-gradient(135deg, #ff5e3a, #ec4899); color: #fff; border-color: transparent;
        }

        .seg-control {
          display: inline-flex; background: #100c1e; border: 1px solid #2f254a;
          border-radius: 999px; padding: 4px; gap: 4px;
        }
        .seg-sm .seg-btn { padding: 5px 11px; font-size: 11.5px; }
        .seg-btn {
          padding: 8px 18px; border-radius: 999px; border: none; background: transparent;
          color: #b7add0; font-weight: 600; font-size: 13px; cursor: pointer;
        }
        .seg-btn.active { background: #ffffff; color: #0d0a1a; }

        .pill-toggle {
          position: relative; width: 52px; height: 30px; border-radius: 999px;
          background: #2f254a; border: none; cursor: pointer; transition: background 0.18s;
        }
        .pill-toggle.on { background: #ff5e3a; }
        .pill-toggle::after {
          content: ""; position: absolute; top: 3px; left: 3px; width: 24px; height: 24px;
          border-radius: 50%; background: #fff; transition: transform 0.18s;
        }
        .pill-toggle.on::after { transform: translateX(22px); }

        .form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(195px, 1fr)); gap: 12px; margin-bottom: 14px; }
        .field { display: flex; flex-direction: column; gap: 5px; }
        .field label { font-size: 12px; color: #a99ec4; font-weight: 600; }
        .field input[type="text"], .field input[type="password"], .field input[type="email"],
        .field input[type="number"], .field input[type="time"], .field select {
          padding: 9px 11px; border-radius: 10px; border: 1px solid #3a2f59;
          background: #100c1e; color: #f8fafc; font-size: 13px;
        }
        .field input[type="color"] {
          width: 100%; height: 38px; border-radius: 10px; border: 1px solid #3a2f59;
          background: #100c1e; cursor: pointer;
        }

        .bri-track { width: 100%; accent-color: #ff5e3a; height: 8px; cursor: pointer; }
        .btn-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
        .btn {
          padding: 9px 15px; border-radius: 999px; border: 1px solid #3a2f59; font-weight: 600;
          font-size: 12.5px; cursor: pointer; background: #261e3d; color: #f8fafc; transition: opacity 0.15s;
        }
        .btn:hover { opacity: 0.9; }
        .btn-primary { background: linear-gradient(135deg, #ff5e3a, #ec4899); color: #fff; border-color: transparent; }
        .btn-accent { background: linear-gradient(135deg, #06b6d4, #6366f1); color: #fff; border-color: transparent; }
        .btn-danger { background: #dc2626; color: #fff; border-color: transparent; }
        .btn-sm { padding: 6px 11px; font-size: 11.5px; }
        .btn-icon { width: 34px; height: 34px; padding: 0; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; }

        .mood-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(112px, 1fr)); gap: 10px; margin: 12px 0; }
        .mood-card {
          background: #241c38; border: 2px solid transparent; border-radius: 16px;
          padding: 14px 10px; text-align: center; cursor: pointer;
        }
        .mood-card.active { border-color: #ff5e3a; background: rgba(255,94,58,0.14); }
        .mood-emoji { font-size: 30px; display: block; margin-bottom: 6px; }
        .mood-name { font-size: 12.5px; font-weight: 600; }

        .gallery-toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; margin-bottom: 12px; }
        .sub-tabs { display: flex; gap: 16px; border-bottom: 1px solid #2b2244; margin-bottom: 14px; overflow-x: auto; }
        .sub-tab {
          background: none; border: none; border-bottom: 2px solid transparent; color: #9c92b8;
          font-weight: 600; font-size: 13px; padding: 8px 2px; cursor: pointer; white-space: nowrap;
        }
        .sub-tab.active { color: #fff; border-bottom-color: #fff; }

        .gallery-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 14px 12px; }
        .eff-tile {
          background: transparent; border: none; display: flex; flex-direction: column;
          align-items: center; gap: 6px; cursor: pointer;
        }
        .eff-preview-wrap {
          position: relative; width: 100%; aspect-ratio: 1 / 1; background: #06040e;
          border-radius: 16px; overflow: hidden; border: 2px solid #28203f;
          transition: border-color 0.15s, transform 0.15s, box-shadow 0.15s;
        }
        .eff-tile:hover .eff-preview-wrap { transform: translateY(-2px); border-color: #4f4178; }
        .eff-tile.preview-active .eff-preview-wrap {
          border-color: #ff5e3a; box-shadow: 0 0 0 3px rgba(255,94,58,0.28);
        }
        .eff-preview-wrap canvas, .eff-preview-wrap img, .eff-preview-wrap video { width: 100%; height: 100%; display: block; object-fit: cover; }
        .eff-label {
          font-size: 12px; font-weight: 500; color: #e9e4f5; text-align: center;
          width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; line-height: 1.25;
        }
        .eff-dot-cache { position: absolute; bottom: 6px; right: 6px; width: 8px; height: 8px; border-radius: 50%; background: #34d399; box-shadow: 0 0 6px #34d399; }
        .eff-dot-fav { position: absolute; top: 6px; right: 6px; font-size: 12px; color: #facc15; text-shadow: 0 1px 4px #000; }
        .preview-sticky { position: sticky; top: 14px; }
        .diag-pre { background: #0a0714; border: 1px solid #2b2244; border-radius: 10px; padding: 10px; font-family: monospace; font-size: 11px; color: #c4b5fd; max-height: 180px; overflow: auto; white-space: pre-wrap; word-break: break-word; }

        .pack-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 16px; }
        .pack-card {
          border-radius: 20px; padding: 16px; min-height: 190px; position: relative;
          display: flex; flex-direction: column; justify-content: space-between;
          border: 1px solid rgba(255,255,255,0.12); cursor: pointer; overflow: hidden;
        }
        .pack-thumbs { display: flex; gap: 4px; }
        .pack-thumbs canvas, .pack-thumbs img, .pack-thumbs video { width: 42px; height: 42px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.22); object-fit: cover; display: block; }
        .pack-name { font-size: 20px; font-weight: 700; margin: 12px 0 4px; }
        .pack-desc { font-size: 12px; color: rgba(255,255,255,0.82); margin: 0 0 10px; }

        .scene-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(185px, 1fr)); gap: 12px; }
        .scene-card { background: #100c1e; border: 1px solid #2b2244; border-radius: 16px; padding: 14px; display: flex; flex-direction: column; gap: 8px; justify-content: space-between; }
        .scene-add { border: 1.5px dashed #ff5e3a; background: rgba(255,94,58,0.06); align-items: center; text-align: center; cursor: pointer; }

        .tag-chip {
          padding: 7px 12px; border-radius: 12px; border: 1px solid #3a2f59;
          background: #241c38; color: #e2daf5; font-size: 12.5px; font-weight: 600; cursor: pointer;
        }
        .tag-chip.active { background: #ff5e3a; border-color: #ff5e3a; color: #fff; }

        .diag-box { background: #100c1e; border: 1px solid #3a2f59; border-radius: 14px; padding: 14px; font-size: 12.5px; line-height: 1.5; color: #cfc6e6; }
        .diag-box.warn { border-color: #f59e0b; background: rgba(245,158,11,0.08); }
        .playlist-table { width: 100%; border-collapse: collapse; margin-bottom: 12px; }
        .playlist-table th, .playlist-table td { text-align: left; padding: 9px 7px; border-bottom: 1px solid #2b2244; font-size: 12.5px; }
        .mem-bar { height: 10px; background: #100c1e; border-radius: 999px; overflow: hidden; margin: 8px 0 14px; border: 1px solid #2b2244; }
        .mem-fill { height: 100%; background: linear-gradient(90deg, #06b6d4, #ff5e3a); }

        .modal-backdrop {
          position: fixed; inset: 0; background: rgba(5,3,12,0.78); z-index: 999;
          display: flex; align-items: center; justify-content: center; padding: 18px;
        }
        .modal-card {
          width: 100%; max-width: 520px; max-height: 88vh; overflow-y: auto;
          background: #1b142d; border: 1px solid #3b2f5c; border-radius: 22px; padding: 22px;
        }
        .modal-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
        .modal-head h3 { margin: 0; font-size: 18px; }
      </style>

      <div class="studio-wrap">
        <div class="top-bar">
          <div class="brand">
            <div class="brand-logo">✦</div>
            <div>
              <h1>Twinkly Studio Pro</h1>
              <p>Полный аналог приложения Twinkly: управление, музыка, таймер, галерея, наборы, кэш и сцены</p>
            </div>
          </div>
          <div class="btn-row">
            <span id="status-pill" class="status-pill status-info">Инициализация...</span>
            <button class="btn btn-sm" id="btn-refresh">↻ Обновить</button>
          </div>
        </div>
        <div id="studio-body"></div>
        <div id="modal-root"></div>
      </div>
    `;
    this.shadowRoot.querySelector("#btn-refresh")?.addEventListener("click", () => this._fetchState());
  }

  _renderContent() {
    const container = this.shadowRoot?.querySelector("#studio-body");
    if (!container) return;

    const dev = this._currentDevice;
    if (!dev) {
      container.innerHTML = `
        <div class="card">
          <h3>Контроллеры Twinkly ещё не добавлены</h3>
          <p>Перейдите в <b>Настройки → Устройства и службы → Добавить интеграцию → Twinkly Pro</b>.</p>
        </div>`;
      return;
    }

    container.innerHTML = `
      <div class="main-grid">
        <div>
          <div class="card">
            <div class="card-title"><span>Устройства (${this._devices.length})</span></div>
            <div class="device-list">
              ${this._devices
                .map((d) => {
                  const isSel = d.entry_id === dev.entry_id;
                  const role = d.sync?.mode || "none";
                  const roleBadge =
                    d.is_music_dongle
                      ? `<span class="badge">MUSIC</span>`
                      : role === "master"
                      ? `<span class="badge badge-master">MASTER</span>`
                      : role === "slave"
                      ? `<span class="badge badge-slave">SLAVE</span>`
                      : "";
                  return `
                    <div class="device-item ${isSel ? "active" : ""}" data-select-entry="${this._esc(d.entry_id)}">
                      <div class="device-item-header">
                        <span><span class="${d.online === false ? "dot-off" : "dot-on"}"></span> ${this._esc(d.name || d.host)}</span>
                        ${roleBadge}
                      </div>
                      <div class="device-meta">
                        <span>${this._esc(d.host || "offline")}</span>
                        ${d.is_music_dongle ? `<span>• TMD01USB</span>` : `<span>• ${Number(d.number_of_led) || 0} ${this._esc(d.led_profile || "RGB")}</span>`}
                        <span>• <b>${this._esc(d.mode || "off")}</b></span>
                        ${d.is_rt_streaming ? `<span class="badge badge-rt">LIVE</span>` : ""}
                      </div>
                    </div>`;
                })
                .join("")}
            </div>
          </div>

          <div class="card preview-sticky">
            <div class="card-title">
              <span id="preview-title">Предпросмотр: ${this._esc(this._genName || this._genPreset)}</span>
              ${
                this._previewView === "garland"
                  ? `<div style="display:flex; align-items:center; gap:8px;">
                      ${
                        this._autoRotate || Math.abs(this._orbitAngle) > 0.001
                          ? `<button class="btn btn-sm" id="btn-reset-angle" title="Вернуть вид спереди">↺ Сброс</button>`
                          : ""
                      }
                      <label style="font-size:11px; cursor:pointer; display:inline-flex; align-items:center; gap:4px; white-space:nowrap;">
                        <input type="checkbox" id="chk-autorotate" ${this._autoRotate ? "checked" : ""}/> Вращать 3D
                      </label>
                    </div>`
                  : ""
              }
            </div>
            <div style="display:flex; justify-content:center; margin-bottom:10px;">
              <div class="seg-control seg-sm" role="group" aria-label="Вид предпросмотра">
                <button class="seg-btn ${this._previewView === "square" ? "active" : ""}" data-preview-view="square">◼ Квадрат</button>
                <button class="seg-btn ${this._previewView === "garland" ? "active" : ""}" data-preview-view="garland">✦ Гирлянда</button>
              </div>
            </div>
            ${(() => {
              const selTpl = this._previewEffectId
                ? this._gallery.find((g) => g.id === this._previewEffectId)
                : null;
              const safeV = selTpl ? this._safeUrl(selTpl.video_url) : "";
              const safeP = selTpl ? this._safeUrl(selTpl.preview_url) : "";
              const fitCss =
                this._fitMode === "contain"
                  ? "contain"
                  : this._fitMode === "stretch"
                  ? "fill"
                  : "cover";
              if (this._previewView === "square" && (safeV || safeP)) {
                return `<div class="preview-media-box">${
                  safeV
                    ? `<video src="${this._esc(safeV)}" autoplay loop muted playsinline style="object-fit:${fitCss};"></video>`
                    : `<img src="${this._esc(safeP)}" alt="${this._esc(selTpl.name)}" style="object-fit:${fitCss};" />`
                }</div>`;
              }
              return `<canvas id="led-preview-canvas" width="160" height="160"></canvas>`;
            })()}
            <div style="margin-top:8px; text-align:center; font-size:11px; color:#9c92b8;">
              Режим маппинга: <b>${this._esc(FIT_MODE_SHORT[this._fitMode])}</b>
            </div>
            ${
              this._previewView === "garland"
                ? `<div style="margin-top:4px; text-align:center; font-size:10.5px; color:${dev.layout?.synthesized ? "#fbbf24" : "#86efac"};">
                    Форма: ${
                      dev.layout?.synthesized
                        ? `примерная (${dev.layout?.coordinates?.length || 0} LED — включите гирлянду для считывания реального маппинга)`
                        : `${this._esc(String(dev.layout?.source || "2d").toUpperCase())} реальный маппинг (${dev.layout?.coordinates?.length || 0} LED)`
                    }
                  </div>`
                : ""
            }
            <div style="margin-top:8px; display:flex; justify-content:center;">
              ${this._renderFitSelector(true)}
            </div>
            <div class="btn-row" style="margin-top:12px; justify-content:center;">
              <button class="btn btn-sm btn-accent" id="btn-preview-rt">▶ Live</button>
              <button class="btn btn-sm btn-primary" id="btn-preview-upload">⬇ Загрузить</button>
              ${
                this._previewEffectId
                  ? `<button class="btn btn-sm" id="btn-preview-cache" title="Скомпилировать и закэшировать все 3 режима (Заполнить / Исходный / Растянуть)">⚡ Кэш 3x</button>
                     <button class="btn btn-sm" id="btn-preview-fav" title="В избранное">${this._favorites.has(this._previewEffectId) ? "★" : "☆"}</button>`
                  : ""
              }
            </div>
            <div class="btn-row" style="margin-top:10px; justify-content:space-between; font-size:11.5px; color:#9c92b8;">
              <span>Кэш: <b>${Number(this._cacheStats.entries) || 0}</b> зап. (${Number(this._cacheStats.total_mb) || 0} МБ)</span>
              <span>Версия: <b>${this._esc(this._version)}</b></span>
            </div>
          </div>
        </div>

        <div>
          <div class="tabs">
            <button class="tab-btn ${this._activeTab === "controls" ? "active" : ""}" data-tab="controls">🎛 Управление</button>
            <button class="tab-btn ${this._activeTab === "gallery" ? "active" : ""}" data-tab="gallery">▦ Галерея (${this._gallery.length})</button>
            <button class="tab-btn ${this._activeTab === "packs" ? "active" : ""}" data-tab="packs">◈ Наборы (${this._packs.length})</button>
            <button class="tab-btn ${this._activeTab === "studio" ? "active" : ""}" data-tab="studio">✦ Генератор</button>
            <button class="tab-btn ${this._activeTab === "playlist" ? "active" : ""}" data-tab="playlist">☰ Плейлист (${dev.movies?.items?.length || 0})</button>
            <button class="tab-btn ${this._activeTab === "devices" ? "active" : ""}" data-tab="devices">⊞ Устройства и Сцены</button>
          </div>
          ${this._renderActiveTab(dev)}
        </div>
      </div>
    `;

    this._renderModal();
    this._bindEvents(dev);
    this._attachTileObserver();
  }

  _renderActiveTab(dev) {
    if (this._activeTab === "controls") return this._renderControlsTab(dev);
    if (this._activeTab === "gallery") return this._renderGalleryTab(dev);
    if (this._activeTab === "packs") return this._renderPacksTab(dev);
    if (this._activeTab === "studio") return this._renderStudioTab();
    if (this._activeTab === "playlist") return this._renderPlaylistTab(dev);
    return this._renderDevicesTab(dev);
  }

  _renderControlsTab(dev) {
    const isOn = dev.mode && dev.mode !== "off";
    const briVal = Number(dev.brightness?.value ?? 100);
    const isRgbw = String(dev.led_profile || "").toUpperCase() === "RGBW";
    const timer = dev.timer || { enabled: false, time_on: -1, time_off: -1 };
    const driversets = dev.music?.driversets || [];
    const drivers = dev.music?.drivers || [];
    const isAuto = dev.music?.mode === "auto" || dev.music?.auto_mode === "on";
    const musicPresetItems = this._musicPresets.map((k) => ({ key: k, label: this._presets[k] || k }));

    return `
      <div class="card">
        <div style="display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:16px; margin-bottom:18px;">
          <div style="display:flex; align-items:center; gap:12px;">
            <button class="pill-toggle ${isOn ? "on" : ""}" id="btn-power-toggle" title="Вкл/Выкл"></button>
            <div>
              <div style="font-size:15px; font-weight:700;">Мощность</div>
              <div style="font-size:12px; color:#9c92b8;">${isOn ? `Активен: ${this._esc(dev.mode.toUpperCase())}` : "Выключено"}</div>
            </div>
          </div>
          ${
            !dev.is_music_dongle
              ? `<div style="flex:1; min-width:200px;">
                  <div style="display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:4px;">
                    <span>Яркость</span><b id="lbl-bri-val">${briVal}%</b>
                  </div>
                  <input type="range" class="bri-track" id="quick-bri" min="0" max="100" value="${briVal}" />
                </div>`
              : ""
          }
        </div>

        <div style="display:flex; justify-content:center; margin-bottom:18px;">
          <div class="seg-control">
            <button class="seg-btn ${this._controlMode === "color" ? "active" : ""}" data-ctrl-mode="color">🎨 Цвет</button>
            <button class="seg-btn ${this._controlMode === "effect" ? "active" : ""}" data-ctrl-mode="effect">✨ Эффект</button>
            <button class="seg-btn ${this._controlMode === "music" ? "active" : ""}" data-ctrl-mode="music">🎵 Музыка</button>
          </div>
        </div>

        ${
          this._controlMode === "color"
            ? `
          <div class="form-grid">
            <div class="field">
              <label>Статический цвет</label>
              <input type="color" id="ctrl-color-picker" value="${this._safeColor(this._pickColor)}" />
            </div>
            ${
              isRgbw
                ? `<div class="field">
                    <label>Белый канал (RGBW): <span id="lbl-white-val">${this._pickWhite}</span></label>
                    <input type="range" class="bri-track" id="ctrl-white-slider" min="0" max="255" value="${this._pickWhite}" />
                  </div>`
                : ""
            }
          </div>
          <div class="btn-row">
            ${["#ff0000", "#ff5e3a", "#facc15", "#22c55e", "#06b6d4", "#3b82f6", "#a855f7", "#ffffff"]
              .map(
                (hex) => `<button class="btn btn-icon" style="background:${hex}; border-color:rgba(255,255,255,0.25);" data-swatch-color="${hex}" title="${hex}"></button>`
              )
              .join("")}
            <button class="btn btn-primary" id="btn-apply-color">Применить цвет</button>
          </div>`
            : this._controlMode === "effect"
            ? `
          <div style="text-align:center; padding:8px 0 14px;">
            <div style="font-size:15px; font-weight:600; margin-bottom:10px;">
              ${dev.mode === "playlist" ? "Используется плейлист" : dev.mode === "rt" ? `Live UDP: ${this._esc(dev.active_rt_preset)}` : `Режим: ${this._esc(dev.mode || "off")}`}
            </div>
            <div class="btn-row" style="justify-content:center; margin-bottom:14px;">
              ${["off", "movie", "playlist", "demo", "rt"]
                .map((m) => `<button class="btn btn-sm ${dev.mode === m ? "btn-primary" : ""}" data-quick-mode="${m}">${m.toUpperCase()}</button>`)
                .join("")}
            </div>
            ${
              (dev.movies?.items || []).length
                ? `<div class="btn-row" style="justify-content:center;">
                    ${(dev.movies.items || [])
                      .map((m) => `<button class="btn btn-sm ${dev.movies?.current_movie_id === m.id && dev.mode === "movie" ? "btn-accent" : ""}" data-play-movie="${Number(m.id)}">▶ ${this._esc(m.name)}</button>`)
                      .join("")}
                  </div>`
                : `<p style="font-size:12.5px; color:#9c92b8;">В памяти устройства пока нет загруженных эффектов — откройте вкладку «Галерея».</p>`
            }
          </div>`
            : `
          <div>
            <div class="btn-row" style="margin-bottom:12px;">
              <button class="btn btn-accent" id="btn-enable-music">🎵 Включить Twinkly Music</button>
              <button class="btn ${isAuto ? "btn-primary" : ""}" id="btn-music-auto">🔀 В случайном порядке</button>
              <button class="btn btn-sm" id="btn-music-next">⏭ Следующий</button>
            </div>
            ${
              driversets.length
                ? `<div class="card-title"><span>Настроения (Moods)</span></div>
                  <div class="mood-grid">
                    ${driversets
                      .map(
                        (ds) => `
                      <div class="mood-card ${dev.music?.current_driverset_id === ds.id ? "active" : ""}" data-music-set="${Number(ds.id)}">
                        <span class="mood-emoji">${this._esc(ds.icon || "🎵")}</span>
                        <span class="mood-name">${this._esc(ds.name)}</span>
                      </div>`
                      )
                      .join("")}
                  </div>`
                : `<div class="mood-grid">
                    ${[
                      { id: 0, icon: "🕺", name: "Dance" },
                      { id: 1, icon: "🎻", name: "Classic" },
                      { id: 2, icon: "🌺", name: "Ambient" },
                    ]
                      .map(
                        (ds) => `
                      <div class="mood-card ${dev.music?.current_driverset_id === ds.id ? "active" : ""}" data-music-set="${ds.id}">
                        <span class="mood-emoji">${ds.icon}</span>
                        <span class="mood-name">${ds.name}</span>
                      </div>`
                      )
                      .join("")}
                  </div>`
            }
            ${
              drivers.length
                ? `<div class="card-title" style="margin-top:10px;"><span>Драйверы устройства (${drivers.length})</span></div>
                  <div class="btn-row">
                    ${drivers
                      .map(
                        (dr) => `<button class="btn btn-sm ${dev.music?.current_driver_id === dr.id ? "btn-primary" : ""}" data-music-driver="${Number(dr.id)}" data-music-uid="${this._esc(dr.unique_id)}">${this._esc(dr.name)}</button>`
                      )
                      .join("")}
                  </div>`
                : `<p style="font-size:12px; color:#9c92b8;">Устройство не вернуло встроенные драйверы. Проверьте, что подключён Twinkly Music или используйте сторонние пресеты ниже.</p>`
            }
            ${
              dev.is_music_dongle
                ? `<div class="field" style="margin-top:14px;">
                    <label>Чувствительность микрофона: <b id="lbl-mic-val">${Number(dev.music?.sensitivity ?? 75)}%</b></label>
                    <input type="range" class="bri-track" id="ctrl-mic-sens" min="0" max="100" value="${Number(dev.music?.sensitivity ?? 75)}" />
                  </div>`
                : `<div style="margin-top:18px; border-top:1px solid #2b2244; padding-top:14px;">
                    <div class="card-title"><span>Сторонние музыкальные пресеты (LedFx / xled_plus)</span></div>
                    <div class="btn-row">
                      ${musicPresetItems
                        .map((mp) => `<button class="btn btn-sm ${dev.active_rt_preset === mp.key ? "btn-accent" : ""}" data-music-rt="${this._esc(mp.key)}">⚡ ${this._esc(mp.label.replace(/^Music:\s*/i, ""))}</button>`)
                        .join("")}
                    </div>
                  </div>`
            }
          </div>`
        }
      </div>

      ${
        !dev.is_music_dongle
          ? `<div class="card">
              <div class="card-title">
                <span>◷ Аппаратный таймер устройства</span>
                <button class="pill-toggle ${timer.enabled ? "on" : ""}" id="btn-timer-toggle"></button>
              </div>
              <div class="form-grid">
                <div class="field">
                  <label>Время ВКЛ.</label>
                  <input type="time" id="timer-on" value="${secToHHMM(timer.time_on)}" />
                </div>
                <div class="field">
                  <label>Время ВЫКЛ.</label>
                  <input type="time" id="timer-off" value="${secToHHMM(timer.time_off)}" />
                </div>
              </div>
              <button class="btn btn-primary btn-sm" id="btn-save-timer">Сохранить таймер на устройстве</button>
            </div>`
          : ""
      }
    `;
  }

  _renderGalleryTab(dev) {
    const items = this._getFilteredGallery();
    const cs = this._cloudStatus || {};
    const uploadedNames = new Set((dev?.movies?.items || []).map((m) => String(m.name || "").toLowerCase()));
    const cachedMap = dev?.cached_effects || {};
    const customCount = this._gallery.filter((i) => i.source === "custom" || i.is_user_custom).length;
    const uploadedCount = this._gallery.filter(
      (i) =>
        uploadedNames.has(String(i.name || "").toLowerCase()) ||
        Boolean(cachedMap[i.id]?.length) ||
        i.cloud_section === "downloaded"
    ).length;
    return `
      <div class="card">
        <div class="gallery-toolbar">
          <div style="display:flex; gap:8px; flex:1; min-width:220px;">
            <input type="text" id="gal-search" placeholder="Поиск названия эффекта..." value="${this._esc(this._gallerySearch)}"
              style="flex:1; padding:9px 14px; border-radius:999px; background:#100c1e; border:1px solid #3a2f59; color:#fff; font-size:13px;" />
            <button class="btn btn-icon" id="btn-open-filters" title="Фильтры">⚙</button>
          </div>
          <div class="btn-row">
            <button class="btn btn-sm" id="btn-open-import">＋ GIF/Видео</button>
            <button class="btn btn-sm btn-accent" id="btn-open-cloud">☁️ Облако${cs.cloud_effects_count ? ` (${cs.cloud_effects_count})` : ""}</button>
            <button class="btn btn-sm btn-primary" id="btn-precompile-all">⚡ Кэш 3 режимов</button>
          </div>
        </div>

        <div style="display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; margin-bottom:10px;">
          ${this._renderFitSelector(true)}
          <label style="font-size:12px; color:#cfc6e6; cursor:pointer; display:flex; align-items:center; gap:6px;">
            <input type="checkbox" id="chk-gal-compat" ${this._galleryCompatOnly ? "checked" : ""} />
            Только подходящие для устройства
          </label>
        </div>

        <div class="sub-tabs">
          <button class="sub-tab ${this._gallerySubTab === "all" ? "active" : ""}" data-gal-sub="all">Все (${this._gallery.length})</button>
          <button class="sub-tab ${this._gallerySubTab === "custom" ? "active" : ""}" data-gal-sub="custom">Мои эффекты (${customCount})</button>
          <button class="sub-tab ${this._gallerySubTab === "uploaded" ? "active" : ""}" data-gal-sub="uploaded">Загруженные / Кэш (${uploadedCount})</button>
          <button class="sub-tab ${this._gallerySubTab === "favorites" ? "active" : ""}" data-gal-sub="favorites">Избранное (${this._favorites.size})</button>
        </div>

        ${
          this._galleryTags.size
            ? `<div class="btn-row" style="margin-bottom:12px;">
                ${Array.from(this._galleryTags)
                  .map((t) => `<span class="badge">${this._esc(t)}</span>`)
                  .join("")}
                <button class="btn btn-sm" id="btn-clear-tags">Сбросить фильтры</button>
              </div>`
            : ""
        }

        <div class="gallery-grid">
          ${
            items.length
              ? items
                  .map((item) => {
                    const isFav = this._favorites.has(item.id);
                    const safeVideo = this._safeUrl(item.video_url);
                    const safePreview = this._safeUrl(item.preview_url);
                    const hasCache = Boolean((dev?.cached_effects?.[item.id] || []).length);
                    const rstyle = item.render_style || "";
                    const fbAttrs = `data-fb-preset="${this._esc(item.preset)}" data-fb-style="${this._esc(rstyle)}" data-fb-params="${this._tileParamsAttr(item)}"`;
                    return `
                      <div class="eff-tile ${this._previewEffectId === item.id ? "preview-active" : ""}" data-gallery-preview="${this._esc(item.id)}" title="${this._esc(item.description || item.name)}">
                        <div class="eff-preview-wrap">
                          ${
                            safeVideo
                              ? `<video data-video-src="${this._esc(safeVideo)}" loop muted playsinline preload="none" ${fbAttrs}></video>`
                              : safePreview
                              ? `<img src="${this._esc(safePreview)}" alt="${this._esc(item.name)}" loading="lazy" ${fbAttrs} />`
                              : `<canvas width="88" height="88" data-tile-preset="${this._esc(item.preset)}" data-tile-style="${this._esc(rstyle)}" data-tile-params="${this._tileParamsAttr(item)}"></canvas>`
                          }
                          ${isFav ? `<span class="eff-dot-fav">★</span>` : ""}
                          ${hasCache ? `<span class="eff-dot-cache" title="В кэше (${(dev.cached_effects[item.id] || []).length}/3)"></span>` : ""}
                        </div>
                        <div class="eff-label">${this._esc(item.name)}</div>
                      </div>`;
                  })
                  .join("")
              : `<p style="color:#9c92b8; font-size:13px;">Ничего не найдено по выбранным фильтрам.</p>`
          }
        </div>
      </div>
    `;
  }

  _renderPacksTab(dev) {
    if (this._activePackId) {
      const pack = this._packs.find((p) => p.id === this._activePackId);
      if (pack) {
        const effs = (pack.effect_ids || [])
          .map((eid) => this._gallery.find((g) => g.id === eid))
          .filter(Boolean);
        return `
          <div class="card">
            <div class="btn-row" style="justify-content:space-between; margin-bottom:14px;">
              <button class="btn btn-sm" id="btn-pack-back">← К наборам</button>
              <button class="btn btn-sm btn-primary" data-precompile-pack="${this._esc(pack.id)}">⚡ Закэшировать весь набор (3 режима)</button>
            </div>
            <h2 style="margin:0 0 6px;">${this._esc(pack.name)}</h2>
            <p style="margin:0 0 14px; color:#b7add0; font-size:13px;">${this._esc(pack.description)}</p>
            <div class="gallery-grid">
              ${effs
                .map((item) => {
                  const safeVideo = this._safeUrl(item.video_url);
                  const safePreview = this._safeUrl(item.preview_url);
                  const isFav = this._favorites.has(item.id);
                  const rstyle = item.render_style || "";
                  const fbAttrs = `data-fb-preset="${this._esc(item.preset)}" data-fb-style="${this._esc(rstyle)}" data-fb-params="${this._tileParamsAttr(item)}"`;
                  return `
                <div class="eff-tile ${this._previewEffectId === item.id ? "preview-active" : ""}" data-gallery-preview="${this._esc(item.id)}" title="${this._esc(item.description || item.name)}">
                  <div class="eff-preview-wrap">
                    ${
                      safeVideo
                        ? `<video data-video-src="${this._esc(safeVideo)}" loop muted playsinline preload="none" ${fbAttrs}></video>`
                        : safePreview
                        ? `<img src="${this._esc(safePreview)}" alt="${this._esc(item.name)}" loading="lazy" ${fbAttrs} />`
                        : `<canvas width="88" height="88" data-tile-preset="${this._esc(item.preset)}" data-tile-style="${this._esc(rstyle)}" data-tile-params="${this._tileParamsAttr(item)}"></canvas>`
                    }
                    ${isFav ? `<span class="eff-dot-fav">★</span>` : ""}
                    ${(dev?.cached_effects?.[item.id] || []).length ? `<span class="eff-dot-cache"></span>` : ""}
                  </div>
                  <div class="eff-label">${this._esc(item.name)}</div>
                </div>`;
                })
                .join("")}
            </div>
          </div>`;
      }
    }

    const categories = ["all", ...new Set(this._packs.map((p) => p.category).filter(Boolean))];
    const visiblePacks = this._packs.filter(
      (p) => this._packCategory === "all" || p.category === this._packCategory
    );

    return `
      <div class="card">
        <div class="card-title"><span>Наборы эффектов</span></div>
        <div class="btn-row" style="margin-bottom:14px;">
          ${categories
            .map(
              (c) => `<button class="btn btn-sm ${this._packCategory === c ? "btn-primary" : ""}" data-pack-cat="${this._esc(c)}">${c === "all" ? "Все" : this._esc(c)}</button>`
            )
            .join("")}
        </div>
        <div class="pack-grid">
          ${visiblePacks
            .map((p) => {
              const thumbs = (p.effect_ids || [])
                .slice(0, 4)
                .map((eid) => this._gallery.find((g) => g.id === eid))
                .filter(Boolean);
              const safeGrad = this._safeGradient(p.accent_gradient);
              return `
                <div class="pack-card" style="background:${safeGrad};" data-open-pack="${this._esc(p.id)}">
                  <div class="pack-thumbs">
                    ${thumbs
                      .map((t) => {
                        const safeV = this._safeUrl(t.video_url);
                        const safeP = this._safeUrl(t.preview_url);
                        const rstyle = t.render_style || "";
                        const fbAttrs = `data-fb-preset="${this._esc(t.preset)}" data-fb-style="${this._esc(rstyle)}" data-fb-params="${this._tileParamsAttr(t)}"`;
                        if (safeV) return `<video data-video-src="${this._esc(safeV)}" loop muted playsinline preload="none" ${fbAttrs}></video>`;
                        if (safeP) return `<img src="${this._esc(safeP)}" alt="${this._esc(t.name)}" loading="lazy" ${fbAttrs} />`;
                        return `<canvas width="88" height="88" data-tile-preset="${this._esc(t.preset)}" data-tile-style="${this._esc(rstyle)}" data-tile-params="${this._tileParamsAttr(t)}"></canvas>`;
                      })
                      .join("")}
                  </div>
                  <div>
                    <div class="pack-name">${this._esc(p.name)}</div>
                    <p class="pack-desc">${this._esc(p.description)}</p>
                    <span class="badge">${(p.effect_ids || []).length} эффектов</span>
                  </div>
                </div>`;
            })
            .join("")}
        </div>
      </div>
    `;
  }

  _renderStudioTab() {
    return `
      <div class="card">
        <div class="card-title"><span>Конструктор 2D/3D эффекта (${Object.keys(this._presets).length} алгоритмов)</span></div>
        <div class="form-grid">
          <div class="field">
            <label>Алгоритм / Пресет</label>
            <select id="gen-preset">
              ${Object.entries(this._presets)
                .map(
                  ([k, label]) => `<option value="${this._esc(k)}" ${this._genPreset === k ? "selected" : ""}>${this._esc(label)}</option>`
                )
                .join("")}
            </select>
          </div>
          <div class="field">
            <label>Название</label>
            <input type="text" id="gen-name" value="${this._esc(this._genName)}" maxlength="32" />
          </div>
          <div class="field">
            <label>Скорость (<span id="lbl-speed">${Number(this._genSpeed)}</span>x)</label>
            <input type="range" class="bri-track" id="gen-speed" min="0.2" max="3.0" step="0.1" value="${Number(this._genSpeed)}" />
          </div>
          <div class="field">
            <label>Масштаб (<span id="lbl-scale">${Number(this._genScale)}</span>x)</label>
            <input type="range" class="bri-track" id="gen-scale" min="0.3" max="3.0" step="0.1" value="${Number(this._genScale)}" />
          </div>
          <div class="field"><label>Основной цвет</label><input type="color" id="gen-c1" value="${this._safeColor(this._genPrimary)}" /></div>
          <div class="field"><label>Вторичный цвет</label><input type="color" id="gen-c2" value="${this._safeColor(this._genSecondary)}" /></div>
          <div class="field"><label>Акцентный цвет</label><input type="color" id="gen-c3" value="${this._safeColor(this._genTertiary)}" /></div>
          <div class="field">
            <label>FPS / Длительность (с)</label>
            <div style="display:flex; gap:8px;">
              <input type="number" id="gen-fps" min="5" max="60" value="${Number(this._genFps)}" style="width:76px;" />
              <input type="number" id="gen-dur" min="1" max="30" value="${Number(this._genDuration)}" style="width:76px;" />
            </div>
          </div>
        </div>
        <div style="margin-bottom:14px;">
          <div style="font-size:12px; color:#a99ec4; font-weight:600; margin-bottom:6px;">Режим маппинга на гирлянду:</div>
          ${this._renderFitSelector(false)}
        </div>
        <div class="btn-row">
          <button class="btn btn-accent" id="btn-start-rt">▶ Live UDP Stream</button>
          <button class="btn btn-primary" id="btn-upload-movie">⬇ Загрузить .movie во флеш</button>
          <button class="btn" id="btn-save-custom">★ В «Мои эффекты»</button>
        </div>
      </div>
    `;
  }

  _renderPlaylistTab(dev) {
    const cap = dev.movies?.max_capacity || 1;
    const avail = dev.movies?.available_frames || 0;
    const usedPct = Math.min(100, Math.max(0, Math.round(((cap - avail) / cap) * 100)));
    const movies = dev.movies?.items || [];
    const inGroup = Boolean(dev.sync?.mode === "master" || dev.sync?.mode === "slave");

    return `
      <div class="card">
        <div class="card-title">
          <span>Флеш-память (${movies.length} / ${dev.movies?.max_movies || 15} слотов)</span>
          <span>Свободно: ${avail} / ${cap} (${100 - usedPct}%)</span>
        </div>
        <div class="mem-bar"><div class="mem-fill" style="width:${usedPct}%;"></div></div>
        <div class="btn-row" style="margin-bottom:14px;">
          <button class="btn btn-danger btn-sm" id="btn-del-all-dev">🗑 Удалить все эффекты с устройства</button>
          ${
            inGroup
              ? `<button class="btn btn-danger btn-sm" id="btn-del-all-grp">🗑 Удалить эффекты со всей группы</button>`
              : ""
          }
          <button class="btn btn-sm" id="btn-clear-cache">Очистить дисковый кэш (${Number(this._cacheStats.total_mb) || 0} МБ)</button>
        </div>
        <div style="display:flex; flex-wrap:wrap; gap:8px;">
          ${
            movies.length
              ? movies
                  .map(
                    (m) => `
              <div style="background:#100c1e; border:1px solid #2b2244; border-radius:12px; padding:8px 11px; display:flex; align-items:center; gap:7px;">
                <span style="font-size:12.5px; font-weight:600;">#${Number(m.id)}: ${this._esc(m.name)}</span>
                <span class="badge">${Number(m.frames_number)}f @ ${Number(m.fps)}fps</span>
                <button class="btn btn-sm btn-accent" data-play-movie="${Number(m.id)}">▶</button>
                <button class="btn btn-sm" data-add-to-playlist="${this._esc(m.unique_id)}" data-movie-name="${this._esc(m.name)}">+ В очередь</button>
              </div>`
                  )
                  .join("")
              : `<span style="color:#9c92b8; font-size:13px;">В памяти гирлянды нет загруженных роликов.</span>`
          }
        </div>
      </div>

      <div class="card">
        <div class="card-title">
          <span>Очередь плейлиста</span>
          <button class="btn btn-sm btn-primary" id="btn-save-playlist">💾 Записать и запустить</button>
        </div>
        ${
          this._playlistDraft.length
            ? `<table class="playlist-table">
                <thead><tr><th>#</th><th>Эффект</th><th>Сек.</th><th>Действия</th></tr></thead>
                <tbody>
                  ${this._playlistDraft
                    .map(
                      (item, idx) => `
                    <tr>
                      <td>${idx + 1}</td>
                      <td><b>${this._esc(item.name)}</b></td>
                      <td><input type="number" min="3" max="3600" value="${Number(item.duration) || 30}" data-pl-dur="${idx}" style="width:74px; padding:5px 7px; border-radius:6px; background:#100c1e; color:#fff; border:1px solid #3a2f59;" /></td>
                      <td>
                        <button class="btn btn-sm" data-pl-up="${idx}">↑</button>
                        <button class="btn btn-sm" data-pl-down="${idx}">↓</button>
                        <button class="btn btn-sm btn-danger" data-pl-del="${idx}">✕</button>
                      </td>
                    </tr>`
                    )
                    .join("")}
                </tbody>
              </table>`
            : `<p style="color:#9c92b8; font-size:13px;">Очередь пуста. Нажмите «+ В очередь» на нужном ролике.</p>`
        }
      </div>
    `;
  }

  _renderDevicesTab(dev) {
    const isOnline = dev.online !== false;
    const isGrouped = dev.sync?.mode === "master" || dev.sync?.mode === "slave";
    return `
      <div class="sub-tabs">
        <button class="sub-tab ${this._devicesSubTab === "devices" ? "active" : ""}" data-dev-sub="devices">Устройства и Группы</button>
        <button class="sub-tab ${this._devicesSubTab === "scenes" ? "active" : ""}" data-dev-sub="scenes">Сцены установки (${this._scenes.length}/20)</button>
      </div>

      ${
        this._devicesSubTab === "scenes"
          ? `<div class="card">
              <div class="card-title"><span>Предустановки</span></div>
              <div class="scene-grid" style="margin-bottom:18px;">
                <div class="scene-card">
                  <div><b>Свет ВКЛ</b><div style="font-size:12px; color:#9c92b8;">Все устройства</div></div>
                  <button class="btn btn-sm btn-primary" data-apply-scene="all_on">Применить</button>
                </div>
                <div class="scene-card">
                  <div><b>Свет ВЫКЛ</b><div style="font-size:12px; color:#9c92b8;">Все устройства</div></div>
                  <button class="btn btn-sm" data-apply-scene="all_off">Применить</button>
                </div>
              </div>
              <div class="card-title"><span>Пользовательские сцены (${this._scenes.length}/20)</span></div>
              <div class="scene-grid">
                <div class="scene-card scene-add" id="btn-open-scene-modal">
                  <b style="color:#ff8a6b; font-size:14px;">+ Создать сцену</b>
                  <span style="font-size:11.5px; color:#9c92b8;">Снимок состояния всех гирлянд</span>
                </div>
                ${this._scenes
                  .map(
                    (s) => `
                  <div class="scene-card">
                    <div>
                      <b>${this._esc(s.name)}</b>
                      <div style="font-size:11px; color:#9c92b8;">${this._esc(s.created_at || "")} • ${(s.devices || []).length} устр.</div>
                    </div>
                    <div class="btn-row">
                      <button class="btn btn-sm btn-primary" data-apply-scene="${this._esc(s.id)}">Применить</button>
                      <button class="btn btn-sm btn-danger" data-del-scene="${this._esc(s.id)}">✕</button>
                    </div>
                  </div>`
                  )
                  .join("")}
              </div>
            </div>`
          : `
      <div class="card">
        <div class="card-title"><span>Настройки: ${this._esc(dev.name || dev.host)}</span></div>
        <div class="form-grid">
          <div class="field">
            <label>Имя устройства</label>
            <div style="display:flex; gap:8px;">
              <input type="text" id="inp-dev-name" value="${this._esc(dev.name || "")}" maxlength="32" style="flex:1;" />
              <button class="btn btn-sm btn-primary" id="btn-rename-dev">Сохранить</button>
            </div>
          </div>
        </div>
        <div class="btn-row" style="margin-bottom:14px;">
          <button class="btn btn-danger btn-sm" id="btn-del-all-dev">🗑 Удалить все эффекты с устройства</button>
          ${isGrouped ? `<button class="btn btn-danger btn-sm" id="btn-del-all-grp">🗑 Удалить эффекты со всей группы</button>` : ""}
        </div>
        <div class="diag-box ${isOnline ? "" : "warn"}">
          <b>🧩 Режим совместимости (Compatibility Mode): ${isOnline ? "ВКЛЮЧЁН ✓" : "ОШИБКА СВЯЗИ ⚠"}</b><br/>
          ${
            isOnline
              ? "Локальный API `/xled/v1/` отвечает штатно. Кнопка отключения намеренно скрыта: если выключить Compatibility Mode в приложении Twinkly, Home Assistant потеряет доступ к гирлянде."
              : `Устройство сейчас недоступно${dev.last_error ? ` (${this._esc(dev.last_error)})` : ""}. Проверьте питание, Wi-Fi и убедитесь, что в официальном приложении Twinkly включён <b>Режим совместимости</b> (Настройки → Информация об объекте).`
          }
        </div>
      </div>

      <div class="card">
        <div class="card-title"><span>Синхрогруппы (Master / Slave Sync)</span></div>
        <div class="form-grid">
          <div class="field">
            <label>Master-контроллер</label>
            <select id="grp-master">
              ${this._devices
                .filter((d) => !d.is_music_dongle)
                .map(
                  (d) => `<option value="${this._esc(d.entry_id)}" ${this._groupMasterId === d.entry_id ? "selected" : ""}>${this._esc(d.name)} (${this._esc(d.host)})</option>`
                )
                .join("")}
            </select>
          </div>
          <div class="field">
            <label>Slaves (ведомые)</label>
            <div style="display:flex; flex-direction:column; gap:6px; background:#100c1e; padding:10px; border-radius:10px; border:1px solid #2b2244;">
              ${this._devices
                .filter((d) => !d.is_music_dongle && d.entry_id !== this._groupMasterId)
                .map(
                  (d) => `<label style="display:flex; align-items:center; gap:8px; cursor:pointer; font-size:12.5px;">
                    <input type="checkbox" value="${this._esc(d.entry_id)}" class="chk-slave" ${this._groupSlaveIds.has(d.entry_id) ? "checked" : ""} />
                    ${this._esc(d.name)} (${this._esc(d.sync?.mode || "none")})
                  </label>`
                )
                .join("") || `<span style="color:#9c92b8; font-size:12px;">Нет других контроллеров</span>`}
            </div>
          </div>
        </div>
        <label style="display:flex; align-items:center; gap:8px; font-size:12.5px; margin-bottom:12px; cursor:pointer;">
          <input type="checkbox" id="chk-grp-compat" ${this._groupCompatMode ? "checked" : ""} />
          Режим совместимости группы (<code>compat_mode</code> для смешанных поколений контроллеров)
        </label>
        <div class="btn-row">
          <button class="btn btn-primary" id="btn-create-group">🔗 Объединить в группу</button>
          <button class="btn btn-danger" id="btn-disband-group">✕ Расформировать группу</button>
        </div>
      </div>`
      }
    `;
  }

  _renderModal() {
    const root = this.shadowRoot?.querySelector("#modal-root");
    if (!root) return;
    if (!this._modal) {
      root.innerHTML = "";
      return;
    }

    if (this._modal === "filters") {
      root.innerHTML = `
        <div class="modal-backdrop" id="modal-bg">
          <div class="modal-card">
            <div class="modal-head"><h3>Фильтры</h3><button class="btn btn-icon" id="modal-close">✕</button></div>
            <div class="card-title"><span>Сортировать по</span></div>
            <div class="btn-row" style="margin-bottom:16px;">
              ${[["oldest", "Сначала старые"], ["newest", "Сначала новые"], ["alpha", "По алфавиту"]]
                .map(([k, lbl]) => `<button class="btn btn-sm ${this._filterDraftSort === k ? "btn-primary" : ""}" data-draft-sort="${k}">${lbl}</button>`)
                .join("")}
            </div>
            <div class="card-title"><span>Стили эффектов</span></div>
            <div style="display:flex; flex-wrap:wrap; gap:8px; margin-bottom:18px;">
              ${this._tags
                .map(
                  (t) => `<button class="tag-chip ${this._filterDraftTags.has(t.id) ? "active" : ""}" data-draft-tag="${this._esc(t.id)}">${this._esc(t.icon)} ${this._esc(t.label)}</button>`
                )
                .join("")}
            </div>
            <div class="btn-row" style="justify-content:space-between;">
              <button class="btn" id="btn-flt-clear">Очистить всё</button>
              <button class="btn btn-primary" id="btn-flt-apply">Применить</button>
            </div>
          </div>
        </div>`;
    } else if (this._modal === "cloud") {
      const cs = this._cloudStatus || {};
      const diag = cs.diagnostics || {};
      const okMap = diag.ok_endpoints || {};
      const okKeys = Object.keys(okMap);
      const probed = diag.endpoints_probed || {};
      const diagSummary = JSON.stringify(
        {
          ok_endpoints: okMap,
          found_effects: diag.found_effects || 0,
          found_packs: diag.found_packs || 0,
          found_tags: diag.found_tags || 0,
          with_gif_preview: diag.with_gif_preview || 0,
          with_video_preview: diag.with_video_preview || 0,
          with_any_preview: diag.with_any_preview || 0,
          aww_fallback_count: diag.aww_fallback_count || 0,
          user_custom_count: diag.user_custom_count || 0,
          categories_found: diag.categories_found || [],
          types_found: diag.types_found || [],
          preview_cache_summary: diag.preview_cache_summary || {},
          custom_effects_sample: diag.custom_effects_sample || [],
          static_or_missing_sample: diag.static_or_missing_sample || [],
          probed_count: Object.keys(probed).length,
          status_codes: probed,
        },
        null,
        2
      );
      root.innerHTML = `
        <div class="modal-backdrop" id="modal-bg">
          <div class="modal-card">
            <div class="modal-head"><h3>Облако Twinkly</h3><button class="btn btn-icon" id="modal-close">✕</button></div>
            <p style="font-size:12.5px; color:#b7add0; margin-top:0;">
              Токен хранится безопасно в Home Assistant (пароль не сохраняется). Синхронизация запускается автоматически раз в день.
            </p>
            <div class="diag-box" style="margin-bottom:14px;">
              Статус: <b>${cs.authenticated ? "Подключено ✓" : "Не выполнено"}</b><br/>
              ${cs.email ? `Аккаунт: <b>${this._esc(cs.email)}</b><br/>` : ""}
              ${cs.last_sync ? `Последняя синхронизация: <b>${this._esc(cs.last_sync)}</b><br/>` : ""}
              Эффектов из облака: <b>${Number(cs.cloud_effects_count) || 0}</b> • Наборов: <b>${Number(cs.cloud_packs_count) || 0}</b>
            </div>
            <div class="form-grid">
              <div class="field"><label>Email (для входа / обновления токена)</label><input type="email" id="cld-email" value="${this._esc(cs.email || "")}" /></div>
              <div class="field"><label>Пароль</label><input type="password" id="cld-pass" placeholder="Не сохраняется" /></div>
            </div>
            <label style="display:flex; align-items:center; gap:8px; font-size:12.5px; margin-bottom:14px; cursor:pointer;">
              <input type="checkbox" id="cld-precompile" />
              Также предкомпилировать встроенные шейдеры (3 режима)
            </label>
            <div class="btn-row" style="justify-content:flex-end; margin-bottom:14px;">
              ${cs.authenticated ? `<button class="btn btn-accent" id="btn-cld-refresh">↻ Сканировать облако</button>` : ""}
              <button class="btn btn-primary" id="btn-cld-login">Войти и синхронизировать</button>
            </div>
            <details>
              <summary style="cursor:pointer; font-size:12.5px; font-weight:600; color:#c4b5fd; margin-bottom:8px;">
                Диагностика облачных эндпоинтов (200 OK: ${okKeys.length} из ${Object.keys(probed).length})
              </summary>
              <pre class="diag-pre" id="cld-diag-json">${this._esc(diagSummary)}</pre>
              <button class="btn btn-sm" id="btn-copy-diag" style="margin-top:8px;">📋 Копировать диагностику</button>
            </details>
          </div>
        </div>`;
    } else if (this._modal === "import_media") {
      root.innerHTML = `
        <div class="modal-backdrop" id="modal-bg">
          <div class="modal-card">
            <div class="modal-head"><h3>Импорт GIF / Изображения / Видео</h3><button class="btn btn-icon" id="modal-close">✕</button></div>
            <p style="font-size:12.5px; color:#b7add0; margin-top:0;">
              Файл сохраняется в HD-качестве для предпросмотра на плитке и автоматически компилируется под каждую вашу гирлянду в 3 режимах маппинга (Заполнить / Исходный / Растянуть).
            </p>
            <div class="form-grid">
              <div class="field"><label>Название эффекта</label><input type="text" id="imp-name" placeholder="Например: Pacman / Ukraine" maxlength="32" /></div>
              <div class="field"><label>FPS анимации (5..30)</label><input type="number" id="imp-fps" min="5" max="30" value="15" /></div>
            </div>
            <div class="field" style="margin-bottom:14px;">
              <label>Выберите файл (GIF, PNG, WebP, JPG, MP4, WebM — до 6 МБ)</label>
              <input type="file" id="imp-file" accept="image/gif,image/png,image/webp,image/jpeg,video/mp4,video/webm" />
            </div>
            <div class="btn-row" style="justify-content:flex-end;">
              <button class="btn" id="modal-close-2">Отмена</button>
              <button class="btn btn-primary" id="btn-imp-submit">Импортировать и кэшировать</button>
            </div>
          </div>
        </div>`;
    } else if (this._modal === "delete_confirm") {
      const targetDev = this._devices.find((d) => d.entry_id === this._deleteConfirmEntryId) || this._currentDevice;
      root.innerHTML = `
        <div class="modal-backdrop" id="modal-bg">
          <div class="modal-card">
            <div class="modal-head"><h3>Подтверждение удаления</h3><button class="btn btn-icon" id="modal-close">✕</button></div>
            <p style="font-size:13.5px; line-height:1.5;">
              Удалить <b>все эффекты и плейлист</b> ${
                this._deleteConfirmIncludeGroup
                  ? `со всей синхрогруппы контроллера <b>${this._esc(targetDev?.name || "")}</b> (Master + все онлайн Slave)?`
                  : `с устройства <b>${this._esc(targetDev?.name || "")}</b>?`
              }
            </p>
            <div class="btn-row" style="justify-content:flex-end; margin-top:16px;">
              <button class="btn" id="modal-close-2">Отмена</button>
              <button class="btn btn-danger" id="btn-confirm-del">Удалить всё</button>
            </div>
          </div>
        </div>`;
    } else if (this._modal === "create_scene") {
      root.innerHTML = `
        <div class="modal-backdrop" id="modal-bg">
          <div class="modal-card">
            <div class="modal-head"><h3>Создать сцену</h3><button class="btn btn-icon" id="modal-close">✕</button></div>
            <div class="field" style="margin-bottom:14px;">
              <label>Название сцены</label>
              <input type="text" id="inp-scene-name" placeholder="Например: Вечерний уют" maxlength="32" />
            </div>
            <p style="font-size:12px; color:#b7add0;">Сохранит текущий режим, яркость и цвет всех онлайн-гирлянд.</p>
            <div class="btn-row" style="justify-content:flex-end;">
              <button class="btn" id="modal-close-2">Отмена</button>
              <button class="btn btn-primary" id="btn-save-scene-confirm">Сохранить</button>
            </div>
          </div>
        </div>`;
    }

    this._bindModalEvents();
  }

  _bindModalEvents() {
    const root = this.shadowRoot;
    const close = () => { this._modal = null; this._renderModal(); };
    root.querySelector("#modal-close")?.addEventListener("click", close);
    root.querySelector("#modal-close-2")?.addEventListener("click", close);
    root.querySelector("#modal-bg")?.addEventListener("click", (e) => { if (e.target.id === "modal-bg") close(); });

    root.querySelectorAll("[data-draft-sort]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._filterDraftSort = btn.getAttribute("data-draft-sort");
        this._renderModal();
      })
    );
    root.querySelectorAll("[data-draft-tag]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const t = btn.getAttribute("data-draft-tag");
        if (this._filterDraftTags.has(t)) this._filterDraftTags.delete(t);
        else this._filterDraftTags.add(t);
        this._renderModal();
      })
    );
    root.querySelector("#btn-flt-clear")?.addEventListener("click", () => {
      this._filterDraftTags.clear();
      this._filterDraftSort = "oldest";
      this._renderModal();
    });
    root.querySelector("#btn-flt-apply")?.addEventListener("click", () => {
      this._galleryTags = new Set(this._filterDraftTags);
      this._gallerySort = this._filterDraftSort;
      this._modal = null;
      this._renderContent();
    });

    root.querySelector("#btn-cld-refresh")?.addEventListener("click", () => {
      const pre = Boolean(root.querySelector("#cld-precompile")?.checked);
      this._runCloudSync("", "", pre);
    });
    root.querySelector("#btn-cld-login")?.addEventListener("click", () => {
      const email = root.querySelector("#cld-email")?.value?.trim() || "";
      const pass = root.querySelector("#cld-pass")?.value || "";
      const pre = Boolean(root.querySelector("#cld-precompile")?.checked);
      this._runCloudSync(email, pass, pre);
    });
    root.querySelector("#btn-copy-diag")?.addEventListener("click", async () => {
      const txt = root.querySelector("#cld-diag-json")?.textContent || "";
      try {
        await navigator.clipboard.writeText(txt);
        this._updateStatus("Диагностика скопирована в буфер обмена", "ok");
      } catch {
        this._updateStatus("Выделите и скопируйте текст вручную", "info");
      }
    });
    root.querySelector("#btn-imp-submit")?.addEventListener("click", async () => {
      if (this._busy.has("import_media")) return;
      const fileInp = root.querySelector("#imp-file");
      const file = fileInp?.files?.[0];
      if (!file) { this._updateStatus("Выберите файл для импорта", "error"); return; }
      const name = root.querySelector("#imp-name")?.value?.trim() || file.name.replace(/\.[^.]+$/, "").slice(0, 32) || "Imported";
      const fps = Math.max(5, Math.min(30, parseInt(root.querySelector("#imp-fps")?.value, 10) || 15));
      this._setBusy("import_media", true, ["#btn-imp-submit"]);
      try {
        await this._importMediaFile(file, name, fps);
      } finally {
        this._setBusy("import_media", false, ["#btn-imp-submit"]);
      }
    });

    root.querySelector("#btn-confirm-del")?.addEventListener("click", () => {
      const incGrp = this._deleteConfirmIncludeGroup;
      const eid = this._deleteConfirmEntryId;
      this._modal = null;
      this._renderModal();
      this._callControl("delete_all_movies", { include_group: incGrp }, eid);
    });

    root.querySelector("#btn-save-scene-confirm")?.addEventListener("click", () => {
      const name = root.querySelector("#inp-scene-name")?.value?.trim() || "Моя сцена";
      this._studioDataAction("save_scene", { name });
    });
  }

  _bindEvents(dev) {
    const root = this.shadowRoot;
    if (!root) return;

    root.querySelectorAll("[data-select-entry]").forEach((el) =>
      el.addEventListener("click", () => {
        this._selectedEntryId = el.getAttribute("data-select-entry");
        this._autoRotate = false;
        this._orbitAngle = 0.0;
        this._syncDraftFromDevice(this._currentDevice);
        this._renderContent();
      })
    );
    root.querySelector("#chk-autorotate")?.addEventListener("change", (e) => {
      if (e.target.checked) {
        this._autoRotate = true;
        this._rotateStartTime = performance.now();
      } else {
        this._autoRotate = false;
        this._orbitAngle = 0.0;
      }
      this._renderContent();
    });
    root.querySelector("#btn-reset-angle")?.addEventListener("click", () => {
      this._autoRotate = false;
      this._orbitAngle = 0.0;
      this._renderContent();
    });
    root.querySelectorAll("[data-preview-view]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._previewView = btn.getAttribute("data-preview-view");
        if (this._previewView === "garland") {
          this._autoRotate = false;
          this._orbitAngle = 0.0;
        }
        this._renderContent();
      })
    );
    root.querySelectorAll("[data-fit-mode]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._fitMode = btn.getAttribute("data-fit-mode");
        this._renderContent();
      })
    );
    root.querySelectorAll("[data-tab]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._activeTab = btn.getAttribute("data-tab");
        this._renderContent();
      })
    );
    root.querySelectorAll("[data-ctrl-mode]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._controlMode = btn.getAttribute("data-ctrl-mode");
        this._renderContent();
      })
    );

    // Controls tab
    root.querySelector("#btn-power-toggle")?.addEventListener("click", () => {
      const isOn = dev.mode && dev.mode !== "off";
      this._callControl("set_mode", { mode: isOn ? "off" : (dev.playlist?.entries?.length ? "playlist" : "movie") });
    });
    root.querySelector("#quick-bri")?.addEventListener("input", (e) => {
      const lbl = root.querySelector("#lbl-bri-val");
      if (lbl) lbl.textContent = `${e.target.value}%`;
    });
    root.querySelector("#quick-bri")?.addEventListener("change", (e) => {
      this._callControl("set_brightness", { value: Number(e.target.value) });
    });
    root.querySelectorAll("[data-quick-mode]").forEach((btn) =>
      btn.addEventListener("click", () => this._callControl("set_mode", { mode: btn.getAttribute("data-quick-mode") }))
    );
    root.querySelector("#ctrl-color-picker")?.addEventListener("input", (e) => { this._pickColor = e.target.value; });
    root.querySelector("#ctrl-white-slider")?.addEventListener("input", (e) => {
      this._pickWhite = Number(e.target.value);
      const lbl = root.querySelector("#lbl-white-val");
      if (lbl) lbl.textContent = String(this._pickWhite);
    });
    const sendColor = (hex) => {
      const clean = String(hex || "#ffffff").replace("#", "");
      const red = parseInt(clean.slice(0, 2), 16) || 0;
      const green = parseInt(clean.slice(2, 4), 16) || 0;
      const blue = parseInt(clean.slice(4, 6), 16) || 0;
      const isRgbw = String(dev.led_profile || "").toUpperCase() === "RGBW";
      this._callControl("set_color", isRgbw ? { red, green, blue, white: this._pickWhite } : { red, green, blue });
    };
    root.querySelectorAll("[data-swatch-color]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._pickColor = btn.getAttribute("data-swatch-color");
        sendColor(this._pickColor);
      })
    );
    root.querySelector("#btn-apply-color")?.addEventListener("click", () => sendColor(this._pickColor));

    // Music
    root.querySelector("#btn-enable-music")?.addEventListener("click", () => this._callControl("set_mode", { mode: "music" }));
    root.querySelector("#btn-music-auto")?.addEventListener("click", () => {
      const isAuto = dev.music?.mode === "auto" || dev.music?.auto_mode === "on";
      this._callControl("set_music_auto", { enabled: !isAuto });
    });
    root.querySelector("#btn-music-next")?.addEventListener("click", () => this._callControl("next_music_driver", {}));
    root.querySelectorAll("[data-music-set]").forEach((el) =>
      el.addEventListener("click", () => this._callControl("select_music_driverset", { driverset_id: Number(el.getAttribute("data-music-set")) }))
    );
    root.querySelectorAll("[data-music-driver]").forEach((btn) =>
      btn.addEventListener("click", () =>
        this._callControl("select_music_driver", {
          driver_id: Number(btn.getAttribute("data-music-driver")),
          unique_id: btn.getAttribute("data-music-uid") || "",
        })
      )
    );
    root.querySelector("#ctrl-mic-sens")?.addEventListener("input", (e) => {
      const lbl = root.querySelector("#lbl-mic-val");
      if (lbl) lbl.textContent = `${e.target.value}%`;
    });
    root.querySelector("#ctrl-mic-sens")?.addEventListener("change", (e) => {
      this._callControl("set_mic_sensitivity", { value: Number(e.target.value) });
    });
    root.querySelectorAll("[data-music-rt]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const key = btn.getAttribute("data-music-rt");
        this._previewEffectId = null;
        this._previewRenderStyle = "";
        this._genPreset = key;
        this._genName = key;
        this._applyStudioEffect("rt", { preset: key, name: key, fps: 28, duration: 5 });
      })
    );

    // Timer
    root.querySelector("#btn-timer-toggle")?.addEventListener("click", () => {
      const enabled = Boolean(dev.timer?.enabled);
      if (enabled) this._callControl("set_timer", { time_on: -1, time_off: -1 });
      else {
        const onS = hhmmToSec(root.querySelector("#timer-on")?.value);
        const offS = hhmmToSec(root.querySelector("#timer-off")?.value);
        this._callControl("set_timer", { time_on: onS, time_off: offS });
      }
    });
    root.querySelector("#btn-save-timer")?.addEventListener("click", () => {
      const onS = hhmmToSec(root.querySelector("#timer-on")?.value);
      const offS = hhmmToSec(root.querySelector("#timer-off")?.value);
      this._callControl("set_timer", { time_on: onS, time_off: offS });
    });

    // Gallery (debounced partial grid re-render to avoid Shadow DOM teardown lag on typing)
    const renderGalleryGridOnly = () => {
      const grid = root.querySelector(".gallery-grid");
      if (!grid) {
        this._renderContent();
        return;
      }
      const items = this._getFilteredGallery(dev);
      grid.innerHTML = items.length
        ? items
            .map((item) => {
              const isFav = this._favorites.has(item.id);
              const safeVideo = this._safeUrl(item.video_url);
              const safePreview = this._safeUrl(item.preview_url);
              const hasCache = Boolean((dev?.cached_effects?.[item.id] || []).length);
              const rstyle = item.render_style || "";
              const fbAttrs = `data-fb-preset="${this._esc(item.preset)}" data-fb-style="${this._esc(rstyle)}" data-fb-params="${this._tileParamsAttr(item)}"`;
              return `
                <div class="eff-tile ${this._previewEffectId === item.id ? "preview-active" : ""}" data-gallery-preview="${this._esc(item.id)}" title="${this._esc(item.description || item.name)}">
                  <div class="eff-preview-wrap">
                    ${
                      safeVideo
                        ? `<video data-video-src="${this._esc(safeVideo)}" loop muted playsinline preload="none" ${fbAttrs}></video>`
                        : safePreview
                        ? `<img src="${this._esc(safePreview)}" alt="${this._esc(item.name)}" loading="lazy" ${fbAttrs} />`
                        : `<canvas width="88" height="88" data-tile-preset="${this._esc(item.preset)}" data-tile-style="${this._esc(rstyle)}" data-tile-params="${this._tileParamsAttr(item)}"></canvas>`
                    }
                    ${isFav ? `<span class="eff-dot-fav">★</span>` : ""}
                    ${hasCache ? `<span class="eff-dot-cache" title="В кэше (${(dev.cached_effects[item.id] || []).length}/3)"></span>` : ""}
                  </div>
                  <div class="eff-label">${this._esc(item.name)}</div>
                </div>`;
            })
            .join("")
        : `<p style="color:#9c92b8; font-size:13px;">Ничего не найдено по выбранным фильтрам.</p>`;
      grid.querySelectorAll("[data-gallery-preview]").forEach((el) =>
        el.addEventListener("click", () => {
          const t = loadTpl(el.getAttribute("data-gallery-preview"));
          if (t) {
            this._updateStatus(`Предпросмотр: ${t.name}`, "info");
            this._renderContent();
          }
        })
      );
      this._attachTileObserver();
    };

    root.querySelector("#gal-search")?.addEventListener("input", (e) => {
      this._gallerySearch = e.target.value;
      if (this._searchTimer) clearTimeout(this._searchTimer);
      this._searchTimer = setTimeout(renderGalleryGridOnly, 140);
    });
    root.querySelectorAll("[data-gal-sub]").forEach((btn) =>
      btn.addEventListener("click", () => { this._gallerySubTab = btn.getAttribute("data-gal-sub"); this._renderContent(); })
    );
    root.querySelector("#chk-gal-compat")?.addEventListener("change", (e) => {
      this._galleryCompatOnly = e.target.checked;
      this._renderContent();
    });
    root.querySelector("#btn-clear-tags")?.addEventListener("click", () => {
      this._galleryTags.clear();
      this._renderContent();
    });
    root.querySelector("#btn-open-filters")?.addEventListener("click", () => {
      this._filterDraftTags = new Set(this._galleryTags);
      this._filterDraftSort = this._gallerySort;
      this._modal = "filters";
      this._renderModal();
    });
    root.querySelector("#btn-open-cloud")?.addEventListener("click", () => {
      this._modal = "cloud";
      this._renderModal();
    });
    root.querySelector("#btn-open-import")?.addEventListener("click", () => {
      this._modal = "import_media";
      this._renderModal();
    });
    root.querySelector("#btn-preview-rt")?.addEventListener("click", () => {
      const tpl = this._gallery.find((g) => g.id === this._previewEffectId);
      this._applyStudioEffect("rt", tpl || null);
    });
    root.querySelector("#btn-preview-upload")?.addEventListener("click", () => {
      const tpl = this._gallery.find((g) => g.id === this._previewEffectId);
      this._applyStudioEffect("upload", tpl || null);
    });
    root.querySelector("#btn-preview-cache")?.addEventListener("click", () => {
      if (this._previewEffectId) this._precompileEffects([this._previewEffectId]);
    });
    root.querySelector("#btn-preview-fav")?.addEventListener("click", () => {
      if (this._previewEffectId) this._studioDataAction("toggle_favorite", { effect_id: this._previewEffectId });
    });
    root.querySelector("#btn-precompile-all")?.addEventListener("click", () => {
      const ids = this._getFilteredGallery().map((i) => i.id);
      this._precompileEffects(ids);
    });

    const loadTpl = (id) => {
      const tpl = this._gallery.find((g) => g.id === id);
      if (!tpl) return null;
      this._previewEffectId = tpl.id;
      this._previewRenderStyle = tpl.render_style || "";
      this._genPreset = tpl.preset;
      this._genName = tpl.name;
      this._genFps = tpl.fps || 22;
      this._genDuration = tpl.duration || 6;
      this._genSpeed = tpl.params?.speed || 1.0;
      this._genScale = tpl.params?.scale || 1.0;
      this._genPrimary = tpl.params?.primary_color || "#ff007f";
      this._genSecondary = tpl.params?.secondary_color || "#00e5ff";
      this._genTertiary = tpl.params?.tertiary_color || "#7c00ff";
      return tpl;
    };
    root.querySelectorAll("[data-gallery-preview]").forEach((el) =>
      el.addEventListener("click", () => {
        const t = loadTpl(el.getAttribute("data-gallery-preview"));
        if (t) {
          this._updateStatus(`Предпросмотр: ${t.name}`, "info");
          this._renderContent();
        }
      })
    );

    // Packs
    root.querySelectorAll("[data-pack-cat]").forEach((btn) =>
      btn.addEventListener("click", () => { this._packCategory = btn.getAttribute("data-pack-cat"); this._renderContent(); })
    );
    root.querySelectorAll("[data-open-pack]").forEach((el) =>
      el.addEventListener("click", () => { this._activePackId = el.getAttribute("data-open-pack"); this._renderContent(); })
    );
    root.querySelector("#btn-pack-back")?.addEventListener("click", () => { this._activePackId = null; this._renderContent(); });
    root.querySelectorAll("[data-precompile-pack]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const p = this._packs.find((x) => x.id === btn.getAttribute("data-precompile-pack"));
        if (p?.effect_ids?.length) this._precompileEffects(p.effect_ids);
      })
    );

    // Generator
    const detachPreviewEffect = (rerenderIfMedia = false) => {
      if (!this._previewEffectId) return;
      const hadMedia = Boolean(root.querySelector(".preview-media-box"));
      this._previewEffectId = null;
      this._previewRenderStyle = "";
      const titleEl = root.querySelector("#preview-title");
      if (titleEl) titleEl.textContent = `Предпросмотр: ${this._genName || this._genPreset}`;
      if (rerenderIfMedia && hadMedia) this._renderContent();
    };
    root.querySelector("#gen-preset")?.addEventListener("change", (e) => {
      this._genPreset = e.target.value;
      this._genName = this._presets?.[this._genPreset] || this._genPreset;
      detachPreviewEffect(true);
    });
    root.querySelector("#gen-name")?.addEventListener("input", (e) => {
      this._genName = e.target.value;
      const titleEl = root.querySelector("#preview-title");
      if (titleEl && !this._previewEffectId) titleEl.textContent = `Предпросмотр: ${this._genName || this._genPreset}`;
    });
    root.querySelector("#gen-speed")?.addEventListener("input", (e) => {
      this._genSpeed = parseFloat(e.target.value);
      const l = root.querySelector("#lbl-speed"); if (l) l.textContent = String(this._genSpeed);
      detachPreviewEffect(true);
    });
    root.querySelector("#gen-scale")?.addEventListener("input", (e) => {
      this._genScale = parseFloat(e.target.value);
      const l = root.querySelector("#lbl-scale"); if (l) l.textContent = String(this._genScale);
      detachPreviewEffect(true);
    });
    root.querySelector("#gen-c1")?.addEventListener("input", (e) => { this._genPrimary = e.target.value; detachPreviewEffect(true); });
    root.querySelector("#gen-c2")?.addEventListener("input", (e) => { this._genSecondary = e.target.value; detachPreviewEffect(true); });
    root.querySelector("#gen-c3")?.addEventListener("input", (e) => { this._genTertiary = e.target.value; detachPreviewEffect(true); });
    root.querySelector("#gen-fps")?.addEventListener("change", (e) => { this._genFps = parseInt(e.target.value, 10) || 24; });
    root.querySelector("#gen-dur")?.addEventListener("change", (e) => { this._genDuration = parseInt(e.target.value, 10) || 6; });
    root.querySelector("#btn-start-rt")?.addEventListener("click", () => this._applyStudioEffect("rt"));
    root.querySelector("#btn-upload-movie")?.addEventListener("click", () => this._applyStudioEffect("upload"));
    root.querySelector("#btn-save-custom")?.addEventListener("click", () => {
      this._studioDataAction("save_custom_effect", {
        name: this._genName || "Мой эффект",
        preset: this._genPreset,
        fps: Number(this._genFps),
        duration: Number(this._genDuration),
        params: {
          primary_color: this._genPrimary,
          secondary_color: this._genSecondary,
          tertiary_color: this._genTertiary,
          speed: Number(this._genSpeed),
          scale: Number(this._genScale),
          fit_mode: this._fitMode,
        },
      });
    });

    // Playlist & Delete All
    root.querySelectorAll("[data-play-movie]").forEach((btn) =>
      btn.addEventListener("click", () => this._callControl("select_movie", { movie_id: Number(btn.getAttribute("data-play-movie")) }))
    );
    root.querySelectorAll("[data-add-to-playlist]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._playlistDraft.push({
          unique_id: btn.getAttribute("data-add-to-playlist"),
          name: btn.getAttribute("data-movie-name") || "Effect",
          duration: 30,
        });
        this._playlistDirty = true;
        this._renderContent();
      })
    );
    root.querySelectorAll("[data-pl-dur]").forEach((inp) =>
      inp.addEventListener("change", (e) => {
        const idx = Number(inp.getAttribute("data-pl-dur"));
        if (this._playlistDraft[idx]) {
          this._playlistDraft[idx].duration = Math.max(3, Number(e.target.value) || 30);
          this._playlistDirty = true;
        }
      })
    );
    root.querySelectorAll("[data-pl-up]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const i = Number(btn.getAttribute("data-pl-up"));
        if (i > 0) {
          [this._playlistDraft[i - 1], this._playlistDraft[i]] = [this._playlistDraft[i], this._playlistDraft[i - 1]];
          this._playlistDirty = true;
          this._renderContent();
        }
      })
    );
    root.querySelectorAll("[data-pl-down]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const i = Number(btn.getAttribute("data-pl-down"));
        if (i < this._playlistDraft.length - 1) {
          [this._playlistDraft[i + 1], this._playlistDraft[i]] = [this._playlistDraft[i], this._playlistDraft[i + 1]];
          this._playlistDirty = true;
          this._renderContent();
        }
      })
    );
    root.querySelectorAll("[data-pl-del]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._playlistDraft.splice(Number(btn.getAttribute("data-pl-del")), 1);
        this._playlistDirty = true;
        this._renderContent();
      })
    );
    root.querySelector("#btn-save-playlist")?.addEventListener("click", () => this._savePlaylist());
    root.querySelector("#btn-clear-cache")?.addEventListener("click", () => this._studioDataAction("clear_cache"));

    const openDeleteConfirm = (includeGroup) => {
      this._deleteConfirmIncludeGroup = includeGroup;
      this._deleteConfirmEntryId = dev.entry_id;
      this._modal = "delete_confirm";
      this._renderModal();
    };
    root.querySelector("#btn-del-all-dev")?.addEventListener("click", () => openDeleteConfirm(false));
    root.querySelector("#btn-del-all-grp")?.addEventListener("click", () => openDeleteConfirm(true));

    // Devices & Scenes
    root.querySelectorAll("[data-dev-sub]").forEach((btn) =>
      btn.addEventListener("click", () => { this._devicesSubTab = btn.getAttribute("data-dev-sub"); this._renderContent(); })
    );
    root.querySelector("#btn-rename-dev")?.addEventListener("click", () => {
      const name = root.querySelector("#inp-dev-name")?.value?.trim() || "";
      if (name) this._callControl("rename_device", { name });
    });
    root.querySelector("#grp-master")?.addEventListener("change", (e) => {
      this._groupMasterId = e.target.value;
      this._groupSlaveIds.delete(this._groupMasterId);
      this._renderContent();
    });
    root.querySelectorAll(".chk-slave").forEach((chk) =>
      chk.addEventListener("change", (e) => {
        if (e.target.checked) this._groupSlaveIds.add(e.target.value);
        else this._groupSlaveIds.delete(e.target.value);
      })
    );
    root.querySelector("#chk-grp-compat")?.addEventListener("change", (e) => { this._groupCompatMode = e.target.checked; });
    root.querySelector("#btn-create-group")?.addEventListener("click", () => this._configureGroup(false));
    root.querySelector("#btn-disband-group")?.addEventListener("click", () => this._configureGroup(true));
    root.querySelector("#btn-open-scene-modal")?.addEventListener("click", () => {
      this._modal = "create_scene";
      this._renderModal();
    });
    root.querySelectorAll("[data-apply-scene]").forEach((btn) =>
      btn.addEventListener("click", () => this._studioDataAction("apply_scene", { scene_id: btn.getAttribute("data-apply-scene") }))
    );
    root.querySelectorAll("[data-del-scene]").forEach((btn) =>
      btn.addEventListener("click", () => this._studioDataAction("delete_scene", { scene_id: btn.getAttribute("data-del-scene") }))
    );
  }
}

if (!customElements.get("twinkly-pro-panel")) {
  customElements.define("twinkly-pro-panel", TwinklyProPanel);
}
