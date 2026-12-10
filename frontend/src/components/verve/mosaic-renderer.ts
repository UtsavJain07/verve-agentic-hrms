import {
  cellAt,
  HUE_COUNT,
  PITCH,
  pointerInfluence,
  POINTER_RADIUS,
  shimmer,
  TILE_RADIUS,
  TILE_SIZE,
  travelAt,
  visibleRange,
} from "./mosaic-field";

/*
 * Draws the mosaic field onto a canvas. This module is loaded on demand, after
 * the page has painted, so it never delays the first view.
 */

/** Sharper than 2× is invisible on a soft background, and 3× costs 2.25 times the pixels. */
const MAX_PIXEL_RATIO = 2;

/** How much of the remaining distance the drawn pointer covers each frame (0-1). */
const POINTER_EASE = 0.14;

/** The longest step the animation clock takes in one frame, so a stalled frame never jumps the field. */
const MAX_FRAME_SECONDS = 1 / 20;

/** How far a tile right under the cursor is pushed away from it, in CSS pixels. */
const POINTER_PUSH = 6;

type Rgb = readonly [number, number, number];

interface Palette {
  ink: string;
  hues: string[];
  /** The cursor glow's colour, as RGB so its alpha can fade. */
  glow: Rgb | null;
}

function parseHex(color: string): Rgb | null {
  const digits = /^#([0-9a-f]{6})$/i.exec(color)?.[1];
  if (!digits) {
    return null;
  }
  const value = Number.parseInt(digits, 16);
  return [value >> 16, (value >> 8) & 0xff, value & 0xff];
}

/** The theme's colours, read from the CSS tokens on <html>, so the canvas follows the theme. */
function readPalette(): Palette {
  const style = getComputedStyle(document.documentElement);
  const token = (name: string) => style.getPropertyValue(name).trim();
  return {
    ink: token("--mosaic-ink"),
    hues: Array.from({ length: HUE_COUNT }, (_, index) => token(`--dept-${index + 1}`)),
    glow: parseHex(token("--terracotta")),
  };
}

export interface MosaicRenderer {
  /** Match the canvas to its on-screen size and redraw. */
  resize(): void;
  /** Re-read the theme colours (after a theme switch) and redraw. */
  refreshPalette(): void;
  /** Start animating: drift, shimmer and the cursor's pull. */
  play(): void;
  /** Stop animating, keeping the last frame on screen. */
  pause(): void;
  /** Draw one still frame without the cursor, for reduced motion. */
  drawStill(): void;
  pointerMoved(clientX: number, clientY: number): void;
  pointerLeft(): void;
  /** Stop for good. */
  destroy(): void;
}

/** Returns null when the browser offers no 2D canvas; the CSS backdrop then stays on its own. */
export function createMosaicRenderer(canvas: HTMLCanvasElement): MosaicRenderer | null {
  const context = canvas.getContext("2d");
  if (!context) {
    return null;
  }
  const ctx = context;

  let palette = readPalette();
  let width = 0;
  let height = 0;
  let pixelRatio = 1;
  /** The animation clock in seconds. It only advances while playing. */
  let seconds = 0;
  let frame = 0;
  let lastFrameTime = 0;
  /** The real pointer (target) and the drawn one, which eases after it, in canvas pixels. */
  const pointer = { x: 0, y: 0, targetX: 0, targetY: 0, strength: 0, inside: false };

  function drawGlow(color: Rgb) {
    const [red, green, blue] = color;
    const gradient = ctx.createRadialGradient(pointer.x, pointer.y, 0, pointer.x, pointer.y, POINTER_RADIUS * 1.4);
    gradient.addColorStop(0, `rgba(${red}, ${green}, ${blue}, ${0.14 * pointer.strength})`);
    gradient.addColorStop(1, `rgba(${red}, ${green}, ${blue}, 0)`);
    ctx.globalAlpha = 1;
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, width, height);
  }

  function drawTiles() {
    const travel = travelAt(seconds);
    const range = visibleRange(width, height, travel.x, travel.y);
    for (let row = range.firstRow; row <= range.lastRow; row += 1) {
      for (let col = range.firstCol; col <= range.lastCol; col += 1) {
        const cell = cellAt(col, row);
        if (!cell.lit) {
          continue;
        }
        let centerX = col * PITCH + travel.x + TILE_SIZE / 2;
        let centerY = row * PITCH + travel.y + TILE_SIZE / 2;
        const distance = Math.hypot(centerX - pointer.x, centerY - pointer.y);
        const pull = pointer.strength * pointerInfluence(distance);
        if (pull > 0 && distance > 0) {
          // Tiles near the cursor lift: they grow, brighten and lean away from it.
          centerX += ((centerX - pointer.x) / distance) * POINTER_PUSH * pull;
          centerY += ((centerY - pointer.y) / distance) * POINTER_PUSH * pull;
        }
        const size = TILE_SIZE * (1 + 0.2 * pull);
        const brighten = cell.hue === null ? 0.1 : 0.4;
        ctx.globalAlpha = Math.min(1, shimmer(cell, seconds) + brighten * pull);
        ctx.fillStyle = cell.hue === null ? palette.ink : (palette.hues[cell.hue] ?? palette.ink);
        ctx.beginPath();
        ctx.roundRect(centerX - size / 2, centerY - size / 2, size, size, TILE_RADIUS);
        ctx.fill();
      }
    }
  }

  function draw() {
    ctx.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    if (palette.glow && pointer.strength > 0.01) {
      drawGlow(palette.glow);
    }
    drawTiles();
  }

  function tick(time: number) {
    const step = lastFrameTime === 0 ? 0 : Math.min((time - lastFrameTime) / 1000, MAX_FRAME_SECONDS);
    lastFrameTime = time;
    seconds += step;
    pointer.x += (pointer.targetX - pointer.x) * POINTER_EASE;
    pointer.y += (pointer.targetY - pointer.y) * POINTER_EASE;
    pointer.strength += ((pointer.inside ? 1 : 0) - pointer.strength) * POINTER_EASE;
    draw();
    frame = requestAnimationFrame(tick);
  }

  function stop() {
    cancelAnimationFrame(frame);
    frame = 0;
  }

  return {
    resize() {
      const box = canvas.getBoundingClientRect();
      pixelRatio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO);
      width = box.width;
      height = box.height;
      canvas.width = Math.round(width * pixelRatio);
      canvas.height = Math.round(height * pixelRatio);
      draw();
    },
    refreshPalette() {
      palette = readPalette();
      draw();
    },
    play() {
      if (frame === 0) {
        lastFrameTime = 0;
        frame = requestAnimationFrame(tick);
      }
    },
    pause: stop,
    drawStill() {
      pointer.inside = false;
      pointer.strength = 0;
      draw();
    },
    pointerMoved(clientX, clientY) {
      const box = canvas.getBoundingClientRect();
      pointer.targetX = clientX - box.left;
      pointer.targetY = clientY - box.top;
      if (!pointer.inside) {
        // Start the glow where the pointer enters instead of sliding in from the last exit.
        pointer.x = pointer.targetX;
        pointer.y = pointer.targetY;
        pointer.inside = true;
      }
    },
    pointerLeft() {
      pointer.inside = false;
    },
    destroy: stop,
  };
}
