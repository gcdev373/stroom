// A small force-directed layout for the entity graph. The server caps every graph at about 60 nodes, so a plain
// O(n^2) simulation is instant and needs no library. Deterministic: the starting positions come from the node ids,
// so the same graph always settles the same way and does not jump when it is redrawn.

export interface LayoutNode { id: string; x: number; y: number; vx: number; vy: number; fixed: boolean; centre: boolean; weight: number }
export interface LayoutEdge { source: string; target: string; strength: number }

function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return (h >>> 0) / 4294967295;
}

export function initialLayout(
  nodes: { id: string; centre: boolean; weight: number }[], width: number, height: number,
): LayoutNode[] {
  return nodes.map((n, i) => {
    const angle = hash(n.id) * Math.PI * 2;
    const ring = n.centre ? 0.12 : 0.25 + 0.25 * hash(`${n.id}#${i}`);
    return {
      id: n.id, centre: n.centre, weight: n.weight, fixed: false, vx: 0, vy: 0,
      x: width / 2 + Math.cos(angle) * ring * width, y: height / 2 + Math.sin(angle) * ring * height,
    };
  });
}

/** Advance the simulation by one step. ``alpha`` cools from 1 to 0 so the picture settles. */
export function tick(nodes: LayoutNode[], edges: LayoutEdge[], width: number, height: number, alpha: number): void {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const repulsion = 2600;
  for (let i = 0; i < nodes.length; i++) {
    for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j];
      let dx = a.x - b.x, dy = a.y - b.y;
      let d2 = dx * dx + dy * dy;
      if (d2 < 1) { dx = hash(a.id + b.id) - 0.5; dy = hash(b.id + a.id) - 0.5; d2 = 1; }
      const f = (repulsion * alpha) / d2;
      const d = Math.sqrt(d2);
      a.vx += (dx / d) * f; a.vy += (dy / d) * f; b.vx -= (dx / d) * f; b.vy -= (dy / d) * f;
    }
  }
  for (const e of edges) {
    const a = byId.get(e.source), b = byId.get(e.target);
    if (!a || !b) continue;
    const dx = b.x - a.x, dy = b.y - a.y;
    const d = Math.max(Math.sqrt(dx * dx + dy * dy), 1);
    const rest = 90 + 30 * (1 - e.strength);
    const f = ((d - rest) / d) * 0.06 * alpha * (0.4 + e.strength);
    a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f;
  }
  for (const n of nodes) {
    // Gravity towards the middle; the centres are held closer so the incident stays in the middle of the picture.
    const g = n.centre ? 0.02 : 0.006;
    n.vx += (width / 2 - n.x) * g * alpha; n.vy += (height / 2 - n.y) * g * alpha;
    if (n.fixed) { n.vx = 0; n.vy = 0; continue; }
    n.vx *= 0.82; n.vy *= 0.82;
    n.x = Math.min(width - 24, Math.max(24, n.x + n.vx));
    n.y = Math.min(height - 24, Math.max(24, n.y + n.vy));
  }
}

export function settle(nodes: LayoutNode[], edges: LayoutEdge[], width: number, height: number, steps = 260,
  start = 1): void {
  for (let i = 0; i < steps; i++) tick(nodes, edges, width, height, Math.max(0.02, start * (1 - i / steps)));
}
