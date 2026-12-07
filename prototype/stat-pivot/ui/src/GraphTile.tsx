// The incident's neighbourhood graph as a compact tile (about a third of the page) beside the incident's chart.
// What the incident is about is drawn in full colour; everything else is context and is dimmed. A key says so.
// Clicking a node shows its details under the graph; "Centre on this" re-centres in place.
import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { GraphSide } from './GraphSide';
import { COLOUR, KIND_NAME } from './graphKinds';
import { GraphView } from './GraphView';
import type { Graph, GraphNode } from './types';

function Key({ graph }: { graph: Graph }) {
  const kinds = [...new Set(graph.nodes.map((n) => n.kind))];
  return (
    <p className="legend small" aria-label="Key">
      {kinds.map((k) => <span key={k}><i style={{ background: COLOUR[k] }} />{KIND_NAME[k] ?? k}</span>)}
      <span><i className="ring red" />open incident</span>
      <span><i className="line" />new connection</span>
      <span><i className="faded" />faded: context, not in the incident</span>
      <span><i className="ring green" />rule recorded</span>
      <span>click a node to show or hide its neighbours; double-click to centre on it</span>
    </p>
  );
}

export function GraphTile({ incidentId }: { incidentId: string }) {
  const [centre, setCentre] = useState<string | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cap, setCap] = useState(30);
  const [expanded, setExpanded] = useState<string[]>([]);
  const first = useRef(true);

  // A different incident or centre starts afresh; expanding a node only adds to the picture (no blank flash).
  useEffect(() => { setExpanded([]); first.current = true; }, [incidentId, centre, cap]);
  useEffect(() => {
    if (first.current) { setGraph(null); setSelected(null); }
    setError(null);
    const keep = first.current ? [] : expanded;
    api.graph(centre ? [centre] : [], centre ? null : incidentId, 1, cap, null, [], keep)
      .then((g) => { first.current = false; setGraph(g); setSelected((s) => (s ? g.nodes.find((n) => n.id === s.id) ?? null : s)); })
      .catch((e) => setError((e as Error).message));
  }, [incidentId, centre, cap, expanded]);

  // One click selects a node and adds (or removes) its neighbours.
  const toggle = (id: string) => setExpanded((x) => (x.includes(id) ? x.filter((y) => y !== id) : [...x, id]));
  const pick = (n: GraphNode | null) => { setSelected(n); if (n && n.kind !== 'group') toggle(n.id); };

  return (
    <section className="panel graph-tile" aria-label="Who and what is connected">
      <header className="panel-head">
        <h3>Who and what is involved</h3>
        {centre && <button className="link" onClick={() => setCentre(null)}>← the incident</button>}
        <a className="small" href={centre ? `#/graph/${encodeURIComponent(centre)}` : `#/graph/incident/${incidentId}`}>Full size →</a>
      </header>
      {error && <p className="error-text" role="alert">{error}</p>}
      {!graph && !error && <p className="muted">Loading…</p>}
      {graph && (
        <>
          <GraphView compact graph={graph} selected={selected?.id ?? null} onSelect={pick}
            onOpen={(n) => n.kind !== 'group' && setCentre(n.id)} />
          <Key graph={graph} />
          <p className="muted small" role="status">{graph.nodes.length} nodes{graph.note ? `. ${graph.note}` : ''}
            {graph.note && cap < 80 && <> <button className="link" onClick={() => setCap(80)}>Show more</button></>}</p>
          {selected && <GraphSide node={selected} onCentre={setCentre} onExpand={toggle} />}
        </>
      )}
    </section>
  );
}
