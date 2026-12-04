// A network graph of entities and their relationships: SVG, pan and zoom, drag, click to select, double-click to open.
// The server has already thinned it (a hard node cap, hubs not expanded, many leaves folded into "N users"), and says
// what it left out; this component only draws it. Colour is the kind of thing, size its activity, a red ring an open
// incident, a green dashed ring a recorded new normal, a dashed red edge a connection that first appeared recently.
import { useEffect, useMemo, useRef, useState } from 'react';
import { COLOUR, KIND_NAME, REL_NAME } from './graphKinds';
import { initialLayout, settle, type LayoutNode } from './layout';
import type { Graph, GraphNode } from './types';

const radius = (n: GraphNode, compact: boolean) =>
  ((n.centre ? 15 : 7) + Math.min(Math.log10((n.events ?? 0) + 10) * 1.6, 7)) * (compact ? 0.8 : 1);
const label = (name: string) => (name.length > 22 ? `${name.slice(0, 21)}…` : name);

export function GraphView({ graph, selected, onSelect, onOpen, compact = false }: {
  graph: Graph; selected: string | null; compact?: boolean;
  onSelect: (node: GraphNode | null) => void; onOpen: (node: GraphNode) => void;
}) {
  const W = compact ? 380 : 900, H = compact ? 380 : 560;
  // Whatever the incident is about is drawn in full; everything else is context and is dimmed.
  const involved = useMemo(() => new Set(graph.nodes.filter((n) => n.centre).map((n) => n.id)), [graph]);
  const dimming = involved.size > 0;
  const [, redraw] = useState(0);
  const layout = useRef<Map<string, LayoutNode>>(new Map());
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const drag = useRef<{ id: string | null; px: number; py: number } | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  const strength = useMemo(() => {
    const top = Math.max(...graph.edges.map((e) => e.events), 1);
    return new Map(graph.edges.map((e) => [`${e.rel}|${e.source}|${e.target}`, Math.log10(e.events + 1) / Math.log10(top + 1)]));
  }, [graph]);

  useEffect(() => {
    const nodes = initialLayout(graph.nodes.map((n) => ({ id: n.id, centre: n.centre, weight: n.events ?? 0 })), W, H);
    const edges = graph.edges.map((e) => ({ source: e.source, target: e.target, strength: strength.get(`${e.rel}|${e.source}|${e.target}`) ?? 0.3 }));
    settle(nodes, edges, W, H);
    layout.current = new Map(nodes.map((n) => [n.id, n]));
    setView({ x: 0, y: 0, k: 1 });
    redraw((v) => v + 1);
  }, [graph, strength, W, H]);

  const point = (e: React.PointerEvent) => {
    const box = svg.current!.getBoundingClientRect();
    return { x: ((e.clientX - box.left) / box.width) * W, y: ((e.clientY - box.top) / box.height) * H };
  };
  const down = (e: React.PointerEvent, id: string | null) => {
    (e.target as Element).setPointerCapture(e.pointerId);
    const p = point(e);
    drag.current = { id, px: p.x, py: p.y };
    e.stopPropagation();
  };
  const move = (e: React.PointerEvent) => {
    if (!drag.current) return;
    const p = point(e);
    const dx = p.x - drag.current.px, dy = p.y - drag.current.py;
    const n = drag.current.id ? layout.current.get(drag.current.id) : undefined;
    if (n) { n.x += dx / view.k; n.y += dy / view.k; n.fixed = true; } else setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }));
    drag.current.px = p.x; drag.current.py = p.y;
    redraw((v) => v + 1);
  };
  const pos = (id: string) => layout.current.get(id);

  return (
    <svg ref={svg} viewBox={`0 0 ${W} ${H}`} className="graph" role="img" aria-label="Network graph of entities and relationships"
      onWheel={(e) => setView({ ...view, k: Math.min(3, Math.max(0.4, view.k * (e.deltaY < 0 ? 1.12 : 0.89))) })}
      onPointerDown={(e) => down(e, null)} onPointerMove={move} onPointerUp={() => { drag.current = null; }} onClick={() => onSelect(null)}>
      <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
        {graph.edges.map((e) => {
          const a = pos(e.source), b = pos(e.target);
          if (!a || !b) return null;
          const s = strength.get(`${e.rel}|${e.source}|${e.target}`) ?? 0.3;
          const lit = selected !== null && (e.source === selected || e.target === selected);
          return (
            <line key={`${e.rel}|${e.source}|${e.target}`} x1={a.x} y1={a.y} x2={b.x} y2={b.y} strokeWidth={0.8 + s * 2.6}
              stroke={e.recent ? '#d9534f' : lit ? '#2f6fb0' : '#aab3bd'} strokeDasharray={e.recent ? '5 3' : undefined}
              opacity={selected && !lit ? 0.2 : dimming && !involved.has(e.source) && !involved.has(e.target) ? 0.3 : 0.85}>
              <title>{`${REL_NAME[e.rel] ?? e.rel}: ${e.events.toLocaleString()} events${e.recent ? ' (new recently)' : ''}`}</title>
            </line>
          );
        })}
        {graph.nodes.map((n) => <NodeShape key={n.id} node={n} at={pos(n.id)} selected={selected === n.id}
          context={dimming && !involved.has(n.id)} compact={compact}
          onDown={(e) => down(e, n.id)} onSelect={onSelect} onOpen={onOpen} />)}
      </g>
    </svg>
  );
}

function NodeShape({ node: n, at, selected, context, compact, onDown, onSelect, onOpen }: {
  node: GraphNode; at: LayoutNode | undefined; selected: boolean; context: boolean; compact: boolean;
  onDown: (e: React.PointerEvent) => void;
  onSelect: (n: GraphNode) => void; onOpen: (n: GraphNode) => void;
}) {
  if (!at) return null;
  const r = radius(n, compact);
  return (
    <g transform={`translate(${at.x} ${at.y})`} className="gnode" tabIndex={0} onPointerDown={onDown}
      opacity={context && !selected ? 0.45 : 1}
      onClick={(e) => { e.stopPropagation(); onSelect(n); }} onDoubleClick={(e) => { e.stopPropagation(); onOpen(n); }}
      onKeyDown={(e) => { if (e.key === 'Enter') onOpen(n); if (e.key === ' ') { e.preventDefault(); onSelect(n); } }}>
      {n.open_incidents > 0 && <circle r={r + 5} fill="none" stroke="#d9534f" strokeWidth={2.5} />}
      {n.new_normals > 0 && <circle r={r + 2.5} fill="none" stroke="#3a9a5a" strokeWidth={2} strokeDasharray="3 2" />}
      {n.kind === 'group'
        ? <rect x={-r} y={-r} width={r * 2} height={r * 2} rx={5} fill={COLOUR.group} stroke={selected ? '#111' : 'none'} strokeWidth={2} />
        : <circle r={r} fill={COLOUR[n.kind] ?? '#888'} stroke={selected ? '#111' : n.hub ? '#fff' : 'none'} strokeWidth={selected ? 2.5 : 1} opacity={n.hub ? 0.8 : 1} />}
      {(!compact || !context || selected) && <text y={r + 12} textAnchor="middle" className="glabel">{label(n.name)}</text>}
      <title>{`${KIND_NAME[n.kind] ?? n.kind} ${n.name}${n.hub ? ' (hub: shown, not expanded)' : ''}${context ? ' · context, not part of the incident' : ''}`}</title>
    </g>
  );
}
