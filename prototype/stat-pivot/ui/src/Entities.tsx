// Entity-centric views. The list: every machine, application, feed, user... ordered by how many open findings relate to
// it. The page (EntityPage.tsx): what is open about one entity, with what was closed before below it for context.
import { useEffect, useState } from 'react';
import { api } from './api';
import { ConcernBadge } from './Overview';
import type { EntityRow } from './types';

export const KIND_LABEL: Record<string, string> = {
  user: 'Users', machine: 'Machines', system: 'Applications', feed: 'Feeds', server: 'Servers', department: 'Departments',
};
export const KIND_ONE: Record<string, string> = {
  user: 'user', machine: 'machine', system: 'application', feed: 'feed', server: 'server', department: 'department',
};

export const entityHref = (kind: string, name: string) => `#/entity/${encodeURIComponent(`${kind}:${name}`)}`;

export function EntityList({ kind }: { kind: string | null }) {
  const [data, setData] = useState<{ entities: EntityRow[]; kinds: { kind: string; with_open: number }[] } | null>(null);
  const [quiet, setQuiet] = useState(false);
  const [q, setQ] = useState('');
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => {
      api.entityList(kind, quiet, q).then(setData).catch((e) => setError((e as Error).message));
    }, q ? 200 : 0);
    return () => clearTimeout(timer);
  }, [kind, quiet, q]);
  if (error) return <p className="error-text" role="alert">{error}</p>;
  return (
    <section className="entity-list">
      <h1>Entities</h1>
      <p className="muted">Everything with something open about it, the busiest first. Open one to see what is open about it
        and what was closed before, and to deal with its findings together.</p>
      <nav className="tabs" aria-label="Kind of entity">
        <a href="#/entities" className={kind === null ? 'active' : ''}>All</a>
        {data?.kinds.map((k) => (
          <a key={k.kind} href={`#/entities/${k.kind}`} className={kind === k.kind ? 'active' : ''}>
            {KIND_LABEL[k.kind]} <span className="muted small">{k.with_open}</span></a>
        ))}
      </nav>
      <div className="form-row">
        <label>Find <input value={q} placeholder="part of a name" onChange={(e) => setQ(e.target.value)} /></label>
        <label><input type="checkbox" checked={quiet} onChange={(e) => setQuiet(e.target.checked)} /> include those with nothing open</label>
      </div>
      {!data && <p className="muted">Loading…</p>}
      {data && data.entities.length === 0 && <p className="muted">Nothing open{kind ? ` for ${KIND_LABEL[kind]?.toLowerCase()}` : ''}.</p>}
      <table className="entities">
        <thead><tr><th>Entity</th><th>Open findings</th><th>Incidents</th><th>Highest concern</th><th>Closed</th></tr></thead>
        <tbody>
          {data?.entities.map((e) => (
            <tr key={e.node}>
              <td><a href={entityHref(e.kind, e.name)}>{e.name}</a> <span className="muted small">{KIND_ONE[e.kind]}</span></td>
              <td><strong>{e.open}</strong></td>
              <td>{e.incidents}</td>
              <td>{e.top_concern > 0 ? <ConcernBadge level={e.top_concern} /> : <span className="muted">-</span>}</td>
              <td className="muted">{e.closed}{e.suppressed ? ` (+${e.suppressed} by rules)` : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
