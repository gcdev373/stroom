// A network graph of entities and their relationships: SVG, pan and zoom, drag, click to select, double-click to open.
// The server has already thinned it (a hard node cap, hubs not expanded, many leaves folded into "N users"), and says
// what it left out; this component only draws it. Colour is the kind of thing, size its activity, a red ring an open
// incident, a green dashed ring a recorded new normal, a dashed red edge a connection that first appeared recently.
import { useEffect, useMemo, useRef, useState } from 'react';
import { COLOUR, KIND_NAME, REL_NAME } from './graphKinds';
import { initialLayout, settle, type LayoutNode } from './layout';
import { RulesHover, type HoverAt } from './RulesHover';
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
  const wrap = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<HoverAt | null>(null);
  const closing = useRef<number | undefined>(undefined);
  // Resting on a node that has rules opens a list of them (with links); leaving closes it after a moment, so the pointer
  // can travel from the node onto the list.
  const keepOpen = () => window.clearTimeout(closing.current);
  const closeSoon = () => { keepOpen(); closing.current = window.setTimeout(() => setHover(null), 250); };
  const hoverNode = (n: GraphNode, box: DOMRect) => {
    keepOpen();
    if (!(n.rules > 0 || n.notes > 0) || !wrap.current) { setHover(null); return; }
    const outer = wrap.current.getBoundingClientRect();
    setHover({ id: n.id, kind: n.kind, name: n.name, x: Math.min(box.right - outer.left + 6, Math.max(outer.width - 330, 0)),
               y: Math.max(box.top - outer.top - 4, 0) });
  };

  const strength = useMemo(() => {
    const top = Math.max(...graph.edges.map((e) => e.events), 1);
    return new Map(graph.edges.map((e) => [`${e.rel}|${e.source}|${e.target}`, Math.log10(e.events + 1) / Math.log10(top + 1)]));
  }, [graph]);

  const moved = useRef(false);
  const centresKey = graph.centres.join('|');
  const lastCentres = useRef('');

  useEffect(() => {
    const before = layout.current;
    const nodes = initialLayout(graph.nodes.map((n) => ({ id: n.id, centre: n.centre, weight: n.events ?? 0 })), W, H);
    const edges = graph.edges.map((e) => ({ source: e.source, target: e.target, strength: strength.get(`${e.rel}|${e.source}|${e.target}`) ?? 0.3 }));
    const same = lastCentres.current === centresKey && before.size > 0;
    if (same) {
      // The picture grew (a node was expanded): keep everything where it was, start each new node beside a neighbour that
      // is already drawn, and let only the new ones settle, so nothing jumps.
      const pinned: LayoutNode[] = [];
      nodes.forEach((n, i) => {
        const old = before.get(n.id);
        if (old) { n.x = old.x; n.y = old.y; n.fixed = old.fixed; if (!old.fixed) pinned.push(n); return; }
        const link = graph.edges.find((e) => (e.source === n.id && before.has(e.target)) || (e.target === n.id && before.has(e.source)));
        const anchor = link ? before.get(link.source === n.id ? link.target : link.source) : undefined;
        if (anchor) { n.x = anchor.x + Math.cos(i * 2.4) * 45; n.y = anchor.y + Math.sin(i * 2.4) * 45; }
      });
      pinned.forEach((n) => { n.fixed = true; });
      settle(nodes, edges, W, H, 140, 0.6);
      pinned.forEach((n) => { n.fixed = false; });
    } else {
      settle(nodes, edges, W, H);
      setView({ x: 0, y: 0, k: 1 });
    }
    lastCentres.current = centresKey;
    layout.current = new Map(nodes.map((n) => [n.id, n]));
    redraw((v) => v + 1);
  }, [graph, strength, W, H, centresKey]);

  const point = (e: React.PointerEvent) => {
    const box = svg.current!.getBoundingClientRect();
    return { x: ((e.clientX - box.left) / box.width) * W, y: ((e.clientY - box.top) / box.height) * H };
  };
  const down = (e: React.PointerEvent, id: string | null) => {
    (e.target as Element).setPointerCapture(e.pointerId);
    const p = point(e);
    moved.current = false;
    drag.current = { id, px: p.x, py: p.y };
    e.stopPropagation();
  };
  const move = (e: React.PointerEvent) => {
    if (!drag.current) return;
    const p = point(e);
    const dx = p.x - drag.current.px, dy = p.y - drag.current.py;
    if (Math.abs(dx) + Math.abs(dy) > 1) moved.current = true;
    const n = drag.current.id ? layout.current.get(drag.current.id) : undefined;
    if (n) { n.x += dx / view.k; n.y += dy / view.k; n.fixed = true; } else setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }));
    drag.current.px = p.x; drag.current.py = p.y;
    redraw((v) => v + 1);
  };
  const pos = (id: string) => layout.current.get(id);

  return (
    <div className="graph-wrap" ref={wrap}>
    <svg ref={svg} viewBox={`0 0 ${W} ${H}`} className="graph" role="img" aria-label="Network graph of entities and relationships"
      onWheel={(e) => setView({ ...view, k: Math.min(3, Math.max(0.4, view.k * (e.deltaY < 0 ? 1.12 : 0.89))) })}
      onPointerDown={(e) => down(e, null)} onPointerMove={move} onPointerUp={() => { drag.current = null; }} onClick={() => { if (!moved.current) onSelect(null); }}>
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
          onDown={(e) => down(e, n.id)} onSelect={(x) => { if (!moved.current) onSelect(x); }} onOpen={onOpen}
          onHover={hoverNode} onLeave={closeSoon} />)}
      </g>
    </svg>
    {hover && <RulesHover at={hover} onEnter={keepOpen} onLeave={closeSoon} />}
    </div>
  );
}

function NodeShape({ node: n, at, selected, context, compact, onDown, onSelect, onOpen, onHover, onLeave }: {
  node: GraphNode; at: LayoutNode | undefined; selected: boolean; context: boolean; compact: boolean;
  onDown: (e: React.PointerEvent) => void;
  onSelect: (n: GraphNode) => void; onOpen: (n: GraphNode) => void;
  onHover: (n: GraphNode, box: DOMRect) => void; onLeave: () => void;
}) {
  if (!at) return null;
  const r = radius(n, compact);
  return (
    <g transform={`translate(${at.x} ${at.y})`} className="gnode" tabIndex={0} onPointerDown={onDown}
      onPointerEnter={(e) => onHover(n, e.currentTarget.getBoundingClientRect())} onPointerLeave={onLeave}
      opacity={context && !selected ? 0.45 : 1}
      onClick={(e) => { e.stopPropagation(); onSelect(n); }} onDoubleClick={(e) => { e.stopPropagation(); onOpen(n); }}
      onKeyDown={(e) => { if (e.key === 'Enter') onOpen(n); if (e.key === ' ') { e.preventDefault(); onSelect(n); } }}>
      {n.open_incidents > 0 && <circle r={r + 5} fill="none" stroke="#d9534f" strokeWidth={2.5} />}
      {n.rules > 0 && <circle r={r + 2.5} fill="none" stroke="#3a9a5a" strokeWidth={2} strokeDasharray="3 2" />}
      {n.notes > 0 && <circle r={r + 11} fill="none" stroke="#c98a00" strokeWidth={1.5} strokeDasharray="6 2" />}
      {n.expanded && <circle r={r + 8} fill="none" stroke="#8aa6c4" strokeWidth={1} strokeDasharray="1 3" />}
      {n.kind === 'group'
        ? <rect x={-r} y={-r} width={r * 2} height={r * 2} rx={5} fill={COLOUR.group} stroke={selected ? '#111' : 'none'} strokeWidth={2} />
        : <circle r={r} fill={COLOUR[n.kind] ?? '#888'} stroke={selected ? '#111' : n.hub ? '#fff' : 'none'} strokeWidth={selected ? 2.5 : 1} opacity={n.hub ? 0.8 : 1} />}
      {(!compact || !context || selected) && <text y={r + 12} textAnchor="middle" className="glabel">{label(n.name)}</text>}
      {/* Nodes with rules get the list above instead of a plain tooltip. */}
      {!(n.rules > 0 || n.notes > 0) && <title>{`${KIND_NAME[n.kind] ?? n.kind} ${n.name}${n.hub ? ' (hub: shown, not expanded)' : ''}${context ? ' · context, not part of the incident' : ''}`}</title>}
    </g>
  );
}
