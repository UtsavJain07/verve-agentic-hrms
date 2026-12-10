/*
 * Geometry of the Verve glyph, shared by the logo, the landing hero and the
 * small illustrations: a 3×3 mosaic. Eight warm tiles run the kiln gradient
 * from terracotta (top left) to marigold (bottom right). The ninth tile, top
 * right, sits slightly out of the grid and glows lapis: it is the agent.
 */

export interface GlyphTile {
  row: number;
  col: number;
  /** True for the offset, glowing lapis tile. */
  agent: boolean;
  /** 0 = terracotta, 1 = marigold: the tile's position along the kiln gradient. */
  warmth: number;
  /** Order in which tiles drop into place on mount (0-8). */
  order: number;
}

/** The agent's cell, counting cells in reading order (0 = top left). */
const AGENT_CELL = 2;

export const GLYPH_TILES: readonly GlyphTile[] = Array.from({ length: 9 }, (_, cell) => {
  const row = Math.floor(cell / 3);
  const col = cell % 3;
  const agent = cell === AGENT_CELL;
  // Warm tiles drop in reading order; the agent arrives last.
  const order = agent ? 8 : cell < AGENT_CELL ? cell : cell - 1;
  return { row, col, agent, warmth: (row + col) / 4, order };
});

/** How far the agent tile sits out of the grid, as a fraction of one tile. */
export const AGENT_OFFSET = { x: 0.2, y: -0.2 } as const;

/** Fill colour for a warm tile: a mix along the current theme's glyph gradient. */
export function warmTileColor(warmth: number): string {
  return `color-mix(in oklab, var(--glyph-warm-start), var(--glyph-warm-end) ${Math.round(warmth * 100)}%)`;
}
