// The incident's neighbourhood graph as a compact tile (about a third of the page) beside the incident's chart.
// What the incident is about is drawn in full colour; everything else is context and is dimmed. A key says so.
// Clicking a node shows its details under the graph; "Centre on this" re-centres in place.
import { useEffect, useState } from 'react';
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
    </p>
  );
}

export function GraphTile({ incidentId }: { incidentId: string }) {
  const [centre, setCentre] = useState<string | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cap, setCap] = useState(30);

  useEffect(() => {
    setGraph(null); setSelected(null); setError(null);
    api.graph(centre ? [centre] : [], centre ? null : incidentId, 1, cap, null, [])
      .then(setGraph).catch((e) => setError((e as Error).message));
  }, [incidentId, centre, cap]);

  return (
    <section className="panel graph-tile" aria-label="Who and what is connected">
      <header className="panel-head">
        <h3>Who and what is involved</h3>
        {centre && <button className="link" onClick={() => setCentre(null)}>\u2190 the incident</button>}
        <a className="small" href={centre ? `#/graph/${encodeURIComponent(centre)}` : `#/graph/incident/${incidentId}`}>Full size \u2192</a>
      </header>
      {error && <p className="error-text" role="alert">{error}</p>}
      {!graph && !error && <p className="muted">Loading\u2026</p>}
      {graph && (
        <>
          <GraphView compact graph={graph} selected={selected?.id ?? null} onSelect={setSelected}
            onOpen={(n) => n.kind !== 'group' && setCentre(n.id)} />
          <Key graph={graph} />
          <p className="muted small" role="status">{graph.nodes.length} nodes{graph.note ? `. ${graph.note}` : ''}
            {graph.note && cap < 80 && <> <button className="link" onClick={() => setCap(80)}>Show more</button></>}</p>
          {selected && <GraphSide node={selected} onCentre={setCentre} />}
        </>
      )}
    </section>
  );
}
