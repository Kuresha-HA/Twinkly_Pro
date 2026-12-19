/**
 * Pure-JS Animated GIF87a/89a Decoder (zero dependencies, works on HTTP & HTTPS).
 * Unlike ImageDecoder (which is [SecureContext]-only and undefined on LAN http:// Home Assistant),
 * this decoder runs identically in every browser and Home Assistant Companion App.
 */

function readU16(bytes, pos) {
  return bytes[pos] | (bytes[pos + 1] << 8);
}

function skipSubBlocks(bytes, pos) {
  const len = bytes.length;
  while (pos < len) {
    const blockSize = bytes[pos++];
    if (blockSize === 0) break;
    pos += blockSize;
  }
  return Math.min(pos, len);
}

function readSubBlocks(bytes, pos) {
  const chunks = [];
  let total = 0;
  const len = bytes.length;
  while (pos < len) {
    const blockSize = bytes[pos++];
    if (blockSize === 0) break;
    const end = Math.min(len, pos + blockSize);
    chunks.push(bytes.subarray(pos, end));
    total += end - pos;
    pos = end;
  }
  const out = new Uint8Array(total);
  let off = 0;
  for (const c of chunks) {
    out.set(c, off);
    off += c.length;
  }
  return { data: out, nextPos: pos };
}

function decodeLzw(minCodeSize, data, pixelCount) {
  if (minCodeSize < 1 || minCodeSize > 11 || pixelCount <= 0) {
    return new Uint8Array(Math.max(0, pixelCount));
  }
  const clearCode = 1 << minCodeSize;
  const eoiCode = clearCode + 1;
  const maxDictSize = 4096;

  // Classic flat-array LZW dictionary (fast, low GC pressure)
  const prefix = new Int32Array(maxDictSize);
  const suffix = new Uint8Array(maxDictSize);
  const stack = new Uint8Array(maxDictSize);

  let codeSize = minCodeSize + 1;
  let codeMask = (1 << codeSize) - 1;
  let nextCode = eoiCode + 1;

  for (let i = 0; i < clearCode; i++) {
    prefix[i] = -1;
    suffix[i] = i;
  }

  const output = new Uint8Array(pixelCount);
  let outPos = 0;

  let bitBuf = 0;
  let bitCount = 0;
  let bytePos = 0;
  const dataLen = data.length;

  let prevCode = -1;
  let firstChar = 0;

  const readCode = () => {
    while (bitCount < codeSize) {
      if (bytePos >= dataLen) return -1;
      bitBuf |= data[bytePos++] << bitCount;
      bitCount += 8;
    }
    const code = bitBuf & codeMask;
    bitBuf >>>= codeSize;
    bitCount -= codeSize;
    return code;
  };

  while (outPos < pixelCount) {
    const code = readCode();
    if (code === -1 || code === eoiCode) break;

    if (code === clearCode) {
      codeSize = minCodeSize + 1;
      codeMask = (1 << codeSize) - 1;
      nextCode = eoiCode + 1;
      prevCode = -1;
      continue;
    }

    let inCode = code;
    let stackTop = 0;

    if (code >= nextCode) {
      if (prevCode < 0 || code > nextCode) break;
      stack[stackTop++] = firstChar;
      inCode = prevCode;
    }

    while (inCode >= clearCode && inCode < maxDictSize && stackTop < maxDictSize) {
      stack[stackTop++] = suffix[inCode];
      const nextP = prefix[inCode];
      if (nextP < 0) break;
      inCode = nextP;
    }
    if (inCode >= 0 && inCode < maxDictSize) {
      firstChar = suffix[inCode];
      stack[stackTop++] = firstChar;
    }

    while (stackTop > 0 && outPos < pixelCount) {
      output[outPos++] = stack[--stackTop];
    }

    if (prevCode >= 0 && nextCode < maxDictSize) {
      prefix[nextCode] = prevCode;
      suffix[nextCode] = firstChar;
      nextCode++;
      if (nextCode > codeMask && codeSize < 12) {
        codeSize++;
        codeMask = (1 << codeSize) - 1;
      }
    }
    prevCode = code;
  }

  return output;
}

function downsampleMaxBox(srcRgba, srcW, srcH, targetSize) {
  const dst = new Uint8ClampedArray(targetSize * targetSize * 4);
  if (srcW <= 0 || srcH <= 0) return dst;

  for (let ty = 0; ty < targetSize; ty++) {
    const sy0 = Math.floor((ty * srcH) / targetSize);
    const sy1 = Math.max(sy0 + 1, Math.floor(((ty + 1) * srcH) / targetSize));
    for (let tx = 0; tx < targetSize; tx++) {
      const sx0 = Math.floor((tx * srcW) / targetSize);
      const sx1 = Math.max(sx0 + 1, Math.floor(((tx + 1) * srcW) / targetSize));

      let sumR = 0, sumG = 0, sumB = 0, sumA = 0, count = 0;
      let peakLum = -1, peakR = 0, peakG = 0, peakB = 0, peakA = 0;

      for (let sy = sy0; sy < sy1 && sy < srcH; sy++) {
        const rowOff = sy * srcW * 4;
        for (let sx = sx0; sx < sx1 && sx < srcW; sx++) {
          const i = rowOff + sx * 4;
          const r = srcRgba[i];
          const g = srcRgba[i + 1];
          const b = srcRgba[i + 2];
          const a = srcRgba[i + 3];
          sumR += r;
          sumG += g;
          sumB += b;
          sumA += a;
          count++;
          const lum = (r * 299 + g * 587 + b * 114) * a;
          if (lum > peakLum) {
            peakLum = lum;
            peakR = r;
            peakG = g;
            peakB = b;
            peakA = a;
          }
        }
      }

      const dIdx = (ty * targetSize + tx) * 4;
      if (count > 0) {
        const avgR = sumR / count;
        const avgG = sumG / count;
        const avgB = sumB / count;
        const avgA = sumA / count;
        // Blend 45% area-average + 55% peak luminance so thin 1px sparks/bursts remain crisp on LEDs
        const avgLum = (avgR * 299 + avgG * 587 + avgB * 114) * avgA;
        if (peakLum > avgLum * 1.4) {
          dst[dIdx] = Math.round(avgR * 0.45 + peakR * 0.55);
          dst[dIdx + 1] = Math.round(avgG * 0.45 + peakG * 0.55);
          dst[dIdx + 2] = Math.round(avgB * 0.45 + peakB * 0.55);
          dst[dIdx + 3] = Math.max(Math.round(avgA), peakA);
        } else {
          dst[dIdx] = Math.round(avgR);
          dst[dIdx + 1] = Math.round(avgG);
          dst[dIdx + 2] = Math.round(avgB);
          dst[dIdx + 3] = Math.round(avgA);
        }
      }
    }
  }
  return dst;
}

/**
 * Decode an animated GIF87a/89a buffer into composited, downsampled RGBA frames.
 * @param {ArrayBuffer | Uint8Array} input
 * @param {{ targetSize?: number, maxFrames?: number }} [options]
 */
export function decodeGifFrames(input, options = {}) {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  if (bytes.length < 14) return null;

  // Header must be "GIF87a" or "GIF89a"
  if (
    bytes[0] !== 0x47 || bytes[1] !== 0x49 || bytes[2] !== 0x46 ||
    bytes[3] !== 0x38 || (bytes[4] !== 0x37 && bytes[4] !== 0x39) || bytes[5] !== 0x61
  ) {
    return null;
  }

  const targetSize = Math.max(8, Math.min(128, Number(options.targetSize) || 64));
  const maxFrames = Math.max(1, Math.min(240, Number(options.maxFrames) || 120));

  const width = readU16(bytes, 6);
  const height = readU16(bytes, 8);
  if (width < 1 || height < 1 || width > 2048 || height > 2048) return null;

  const lsdPacked = bytes[10];
  const hasGct = (lsdPacked & 0x80) !== 0;
  const gctSize = hasGct ? 1 << ((lsdPacked & 0x07) + 1) : 0;
  let pos = 13;

  let gct = null;
  if (hasGct) {
    const gctBytes = gctSize * 3;
    if (pos + gctBytes > bytes.length) return null;
    gct = bytes.subarray(pos, pos + gctBytes);
    pos += gctBytes;
  }

  const canvas = new Uint8ClampedArray(width * height * 4);
  const frames = [];
  const durations = [];
  let totalMs = 0;

  // Graphic Control Extension state (reset after every image block)
  let disposal = 0;
  let transparentFlag = false;
  let transparentIndex = -1;
  let delayMs = 80;

  const resetGce = () => {
    disposal = 0;
    transparentFlag = false;
    transparentIndex = -1;
    delayMs = 80;
  };

  while (pos < bytes.length && frames.length < maxFrames) {
    const intro = bytes[pos++];
    if (intro === 0x3b) break; // Trailer

    if (intro === 0x21) {
      // Extension block
      if (pos >= bytes.length) break;
      const label = bytes[pos++];
      if (label === 0xf9 && pos + 6 <= bytes.length) {
        const blockSize = bytes[pos++];
        if (blockSize === 4) {
          const gcePacked = bytes[pos];
          disposal = (gcePacked >> 2) & 0x07;
          transparentFlag = (gcePacked & 0x01) !== 0;
          const delayCs = readU16(bytes, pos + 1);
          delayMs = delayCs > 0 ? Math.max(30, Math.min(2000, delayCs * 10)) : 80;
          transparentIndex = bytes[pos + 3];
          pos += 4;
          pos = skipSubBlocks(bytes, pos);
        } else {
          pos += blockSize;
          pos = skipSubBlocks(bytes, pos);
        }
      } else {
        pos = skipSubBlocks(bytes, pos);
      }
      continue;
    }

    if (intro !== 0x2c) {
      // Unknown padding byte; stop gracefully if trailer-like or corrupted
      continue;
    }

    if (pos + 9 > bytes.length) break;
    const left = readU16(bytes, pos);
    const top = readU16(bytes, pos + 2);
    const imgW = readU16(bytes, pos + 4);
    const imgH = readU16(bytes, pos + 6);
    const imgPacked = bytes[pos + 8];
    pos += 9;

    const hasLct = (imgPacked & 0x80) !== 0;
    const interlaced = (imgPacked & 0x40) !== 0;
    const lctSize = hasLct ? 1 << ((imgPacked & 0x07) + 1) : 0;

    let colorTable = gct;
    if (hasLct) {
      const lctBytes = lctSize * 3;
      if (pos + lctBytes > bytes.length) break;
      colorTable = bytes.subarray(pos, pos + lctBytes);
      pos += lctBytes;
    }

    if (pos >= bytes.length) break;
    const minCodeSize = bytes[pos++];
    const sub = readSubBlocks(bytes, pos);
    pos = sub.nextPos;

    if (!colorTable || imgW < 1 || imgH < 1) {
      resetGce();
      continue;
    }

    const prevCanvas = disposal === 3 ? new Uint8ClampedArray(canvas) : null;
    const indices = decodeLzw(minCodeSize, sub.data, imgW * imgH);
    const tableCount = Math.floor(colorTable.length / 3);

    const drawRow = (srcRow, dstRow) => {
      const dy = top + dstRow;
      if (dy < 0 || dy >= height) return;
      const srcOff = srcRow * imgW;
      const dstRowOff = dy * width * 4;
      for (let x = 0; x < imgW; x++) {
        const dx = left + x;
        if (dx < 0 || dx >= width) continue;
        const ci = indices[srcOff + x];
        if (transparentFlag && ci === transparentIndex) continue;
        if (ci >= tableCount) continue;
        const cOff = ci * 3;
        const dOff = dstRowOff + dx * 4;
        canvas[dOff] = colorTable[cOff];
        canvas[dOff + 1] = colorTable[cOff + 1];
        canvas[dOff + 2] = colorTable[cOff + 2];
        canvas[dOff + 3] = 255;
      }
    };

    if (interlaced) {
      const passStart = [0, 4, 2, 1];
      const passStep = [8, 8, 4, 2];
      let srcRow = 0;
      for (let p = 0; p < 4; p++) {
        for (let y = passStart[p]; y < imgH; y += passStep[p]) {
          drawRow(srcRow++, y);
        }
      }
    } else {
      for (let y = 0; y < imgH; y++) {
        drawRow(y, y);
      }
    }

    const frameRgba = downsampleMaxBox(canvas, width, height, targetSize);
    frames.push(frameRgba);
    durations.push(delayMs);
    totalMs += delayMs;

    if (disposal === 2) {
      const xEnd = Math.min(width, left + imgW);
      const yEnd = Math.min(height, top + imgH);
      for (let y = Math.max(0, top); y < yEnd; y++) {
        const rowOff = y * width * 4;
        for (let x = Math.max(0, left); x < xEnd; x++) {
          const dOff = rowOff + x * 4;
          canvas[dOff] = 0;
          canvas[dOff + 1] = 0;
          canvas[dOff + 2] = 0;
          canvas[dOff + 3] = 0;
        }
      }
    } else if (disposal === 3 && prevCanvas) {
      canvas.set(prevCanvas);
    }

    resetGce();
  }

  if (frames.length === 0) return null;
  return {
    width: targetSize,
    height: targetSize,
    sourceWidth: width,
    sourceHeight: height,
    frames,
    durations,
    totalMs: Math.max(1, totalMs),
  };
}

/**
 * Select the current composited frame from a decoded GIF at `timeMs`.
 * @param {{ width: number, frames: Uint8ClampedArray[], durations: number[], totalMs: number } | null} decoded
 * @param {number} timeMs
 */
export function sampleDecodedGif(decoded, timeMs) {
  if (!decoded || !decoded.frames || decoded.frames.length === 0) return null;
  if (decoded.frames.length === 1 || decoded.totalMs <= 0) {
    return { data: decoded.frames[0], size: decoded.width, frameIndex: 0 };
  }
  let tMs = ((timeMs % decoded.totalMs) + decoded.totalMs) % decoded.totalMs;
  for (let i = 0; i < decoded.durations.length; i++) {
    tMs -= decoded.durations[i];
    if (tMs < 0) {
      return { data: decoded.frames[i], size: decoded.width, frameIndex: i };
    }
  }
  const last = decoded.frames.length - 1;
  return { data: decoded.frames[last], size: decoded.width, frameIndex: last };
}
