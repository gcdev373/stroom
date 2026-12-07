// Browse entities and their relationships. Three starting points, all thinned on the server so that none of them is a
// hairball: the estate (departments, applications, feeds, servers), the neighbourhood of an incident, and the
// neighbourhood of any entity found by search.
import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { GraphSide } from './GraphSide';
import { COLOUR, KIND_NAME, REL_FILTERS } from './graphKinds';
import { GraphView } from './GraphView';
import { go } from './router';
import type { EntityHit, Graph, GraphNode } from './types';

function Legend() {
  return (
    <p className="legend small">
      {Object.keys(COLOUR).map((k) => <span key={k}><i style={{ background: COLOUR[k] }} />{KIND_NAME[k]}</span>)}
      <span><i className="ring red" />open incident</span>
      <span><i className="ring green" />new normal recorded</span>
      <span><i className="line" />new connection (dashed)</span>
    </p>
  );
}

function Search({ onPick }: { onPick: (id: string) => void }) {
  const [text, setText] = useState('');
  const [hits, setHits] = useState<EntityHit[]>([]);
  useEffect(() => {
    if (text.trim().length < 2) { setHits([]); return; }
    const t = setTimeout(() => api.entities(text.trim(), null).then(setHits).catch(() => setHits([])), 200);
    return () => clearTimeout(t);
  }, [text]);
  return (
    <div className="graph-search">
      <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Find a user, machine, application…" aria-label="Find an entity" />
      {hits.length > 0 && (
        <ul role="listbox">
          {hits.map((h) => (
            <li key={`${h.kind}:${h.id}`}><button className="link" onClick={() => { setText(''); onPick(`${h.kind}:${h.id}`); }}>
              {h.id} <span className="muted small">{KIND_NAME[h.kind] ?? h.kind} · {h.events.toLocaleString()} events</span></button></li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function GraphPage({ centre, incident }: { centre: string | null; incident: string | null }) {
  const [graph, setGraph] = useState<Graph | null>(null);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [depth, setDepth] = useState(2);
  const [cap, setCap] = useState(60);
  const [recent, setRecent] = useState(false);
  const [rels, setRels] = useState<string[]>([]);
  const [expanded, setExpanded] = useState<string[]>([]);
  const fresh = useRef(true);
  const estate = !centre && !incident;

  useEffect(() => { setExpanded([]); fresh.current = true; }, [centre, incident, depth, cap, recent, rels]);
  useEffect(() => {
    if (fresh.current) { setGraph(null); setSelected(null); }
    setError(null);
    const load = estate
      ? api.estate()
      : api.graph(centre ? [centre] : [], incident, depth, cap, recent ? 14 : null, rels, fresh.current ? [] : expanded);
    load.then((g) => { fresh.current = false; setGraph(g); setSelected((s) => (s ? g.nodes.find((n) => n.id === s.id) ?? null : s)); })
      .catch((e) => setError((e as Error).message));
  }, [centre, incident, depth, cap, recent, rels, estate, expanded]);

  // On the estate a click opens the node's neighbourhood (its neighbours are the whole point); elsewhere it expands in place.
  const toggleExpand = (id: string) => setExpanded((x) => (x.includes(id) ? x.filter((y) => y !== id) : [...x, id]));
  const pick = (n: GraphNode | null) => { setSelected(n); if (n && n.kind !== 'group' && !estate) toggleExpand(n.id); };

  const centreOn = (id: string) => go({ name: 'graph', centre: id, incident: null });
  const toggle = (key: string) => setRels((r) => (r.includes(key) ? r.filter((x) => x !== key) : [...r, key]));

  return (
    <section>
      <header className="list-head">
        <h1>{incident ? 'What is connected to this incident' : centre ? `Around ${centre.split(':')[1]}` : 'The estate'}</h1>
        {!estate && <a href="#/graph">← estate</a>}
        <Search onPick={centreOn} />
      </header>
      {estate && <p className="muted">Departments, applications, feeds and servers. People and machines are left out because
        there are thousands of them; search for one, or click a node here, to see its neighbourhood.</p>}
      {!estate && (
        <div className="graph-controls">
          <label>Reach<select value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
            <option value={1}>Direct connections</option><option value={2}>Two steps (hubs not expanded)</option></select></label>
          <label>Most nodes<select value={cap} onChange={(e) => setCap(Number(e.target.value))}>
            {[30, 60, 100, 150].map((n) => <option key={n} value={n}>{n}</option>)}</select></label>
          <label><input type="checkbox" checked={recent} onChange={(e) => setRecent(e.target.checked)} /> Active in the last 14 days</label>
          <details><summary>Relationship types{rels.length ? ` (${rels.length})` : ' (all)'}</summary>
            {REL_FILTERS.map((f) => (
              <label key={f.key} className="block"><input type="checkbox" checked={rels.includes(f.key)} onChange={() => toggle(f.key)} /> {f.label}</label>
            ))}</details>
        </div>
      )}
      {error && <p className="error-text" role="alert">{error}</p>}
      {!graph && !error && <p className="muted">Loading…</p>}
      {graph && (
        <>
          <p className="muted small" role="status">{graph.nodes.length} nodes, {graph.edges.length} connections.
            {graph.note ? ` ${graph.note}` : ''}
            {graph.note && cap < 150 && !estate && <> <button className="link" onClick={() => setCap(Math.min(150, cap * 2))}>Show more</button></>}</p>
          <div className="graph-layout">
            <div className="panel graph-box"><GraphView graph={graph} selected={selected?.id ?? null} onSelect={pick}
              onOpen={(n) => n.kind !== 'group' && centreOn(n.id)} /></div>
            {selected && <GraphSide node={selected} onCentre={centreOn} onExpand={estate ? undefined : toggleExpand} />}
          </div>
          <Legend />
        </>
      )}
    </section>
  );
}
