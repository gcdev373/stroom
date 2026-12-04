// The incident's neighbourhood graph as a tile on the incident page. Clicking a node selects it; "Centre on this"
// re-centres the tile in place (no navigation). The full-page graph remains for wandering further.
import { useEffect, useState } from 'react';
import { api } from './api';
import { GraphSide } from './GraphSide';
import { GraphView } from './GraphView';
import type { Graph, GraphNode } from './types';

export function GraphTile({ incidentId }: { incidentId: string }) {
  const [centre, setCentre] = useState<string | null>(null);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cap, setCap] = useState(40);

  useEffect(() => {
    setGraph(null); setSelected(null); setError(null);
    api.graph(centre ? [centre] : [], centre ? null : incidentId, 2, cap, null, [])
      .then(setGraph).catch((e) => setError((e as Error).message));
  }, [incidentId, centre, cap]);

  return (
    <section className="panel graph-tile" aria-label="Who and what is connected">
      <header className="panel-head">
        <h3>Who and what is connected</h3>
        {centre && <button className="link" onClick={() => setCentre(null)}>← back to the incident</button>}
        <a className="small" href={centre ? `#/graph/${encodeURIComponent(centre)}` : `#/graph/incident/${incidentId}`}>Open full size →</a>
      </header>
      {error && <p className="error-text" role="alert">{error}</p>}
      {!graph && !error && <p className="muted">Loading…</p>}
      {graph && (
        <>
          <p className="muted small" role="status">{graph.nodes.length} nodes. {graph.note ?? ''}
            {graph.note && cap < 100 && <> <button className="link" onClick={() => setCap(100)}>Show more</button></>}</p>
          <div className="graph-layout">
            <div className="graph-box"><GraphView graph={graph} selected={selected?.id ?? null} onSelect={setSelected}
              onOpen={(n) => n.kind !== 'group' && setCentre(n.id)} /></div>
            {selected && <GraphSide node={selected} onCentre={(id) => { setCentre(id); }} />}
          </div>
        </>
      )}
    </section>
  );
}
