// The side panel of the graph page: what the selected node is, its strongest relationships, its incidents, and
// the ways on (centre the graph on it, open its page of relationships, set a new normal from an incident).
import { useEffect, useState } from 'react';
import { api } from './api';
import { when } from './format';
import { KIND_NAME, REL_NAME } from './graphKinds';
import type { EntityPage, GraphNode } from './types';

export function GraphSide({ node, onCentre, onExpand }: {
  node: GraphNode; onCentre: (id: string) => void;
  /** Show or hide this node's neighbours in the picture (a click on the node does the same). */
  onExpand?: (id: string) => void;
}) {
  const [page, setPage] = useState<EntityPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const plain = node.kind !== 'group';
  useEffect(() => {
    setPage(null);
    setError(null);
    if (plain) api.entity(node.kind, node.name).then(setPage).catch((e) => setError((e as Error).message));
  }, [node.id, plain, node.kind, node.name]);

  return (
    <aside className="panel graph-side" aria-live="polite">
      <h2>{node.name}</h2>
      <p className="muted small">{KIND_NAME[node.kind] ?? node.kind}
        {node.hub ? ' · a hub: connected to many, so not expanded through' : ''}</p>
      {node.kind === 'group' && (
        <>
          <p>{node.count?.toLocaleString()} {node.of}s, folded into one node because there are too many to draw.
            Examples: {node.members?.slice(0, 6).map((m) => m.split(':')[1]).join(', ')}…</p>
          <p className="muted small">Centre the graph on one of them to see it in detail.</p>
        </>
      )}
      {plain && (
        <>
          {node.events !== undefined && <p className="small">{node.events.toLocaleString()} events
            {node.first_seen ? ` · first seen ${when(node.first_seen)}` : ''}</p>}
          <p>
            {onExpand && <button onClick={() => onExpand(node.id)}>{node.expanded ? 'Hide its neighbours' : 'Show its neighbours'}</button>}{' '}
            <button className="secondary" onClick={() => onCentre(node.id)}>Centre on this</button>{' '}
            <a href={`#/entity/${encodeURIComponent(node.id)}`}>Its findings →</a>
          </p>
          {node.open_incidents > 0 && <p><span className="badge degraded">{node.open_incidents} open incident{node.open_incidents === 1 ? '' : 's'}</span></p>}
          {(page?.rules?.length ?? 0) > 0 && (
            <details open>
              <summary><span className="badge source">{page?.rules?.length} rule{page?.rules?.length === 1 ? '' : 's'} recorded</span></summary>
              <ul className="small">{page?.rules?.map((r) => (
                <li key={r.rule_id}><a href={`#/rules/${r.rule_id}`}>{r.summary}</a>
                  <br /><span className="muted">{r.reason ?? 'No reason recorded.'}</span></li>
              ))}</ul>
            </details>
          )}
          {(page?.notes?.length ?? 0) > 0 && (
            <details open>
              <summary><span className="badge late">{page?.notes?.length} note{page?.notes?.length === 1 ? '' : 's'}</span></summary>
              <ul className="small">{page?.notes?.map((n) => (
                <li key={n.annotation_id}><strong>{n.label === 'watch' ? 'Being watched' : 'Source-quality problem'}</strong>
                  <br /><span className="muted">{n.note ?? 'No reason recorded.'}</span>
                  {n.incident_id && <> · <a href={`#/incident/${n.incident_id}`}>incident</a></>}</li>
              ))}</ul>
            </details>
          )}
          {node.rules > 0 && !page && <p><span className="badge source">{node.rules} rule{node.rules === 1 ? '' : 's'} recorded</span></p>}
          {error && <p className="error-text" role="alert">{error}</p>}
          {page?.incidents.map((i) => (
            <p key={i.incident_id} className="small"><a href={`#/incident/${i.incident_id}`}>{i.headline}</a></p>
          ))}
          {page?.relationships.map((r) => (
            <details key={`${r.rel}-${r.other_kind}`}>
              <summary>{REL_NAME[r.rel] ?? r.rel} {KIND_NAME[r.other_kind]?.toLowerCase()}s ({r.total.toLocaleString()})</summary>
              <ul className="small">
                {r.items.slice(0, 12).map((it) => (
                  <li key={it.other}>
                    <a href={`#/graph/${encodeURIComponent(`${r.other_kind}:${it.other}`)}`}>{it.other}</a>{' '}
                    <span className="muted">{it.events.toLocaleString()} events, {it.active_days} day{it.active_days === 1 ? '' : 's'}</span>
                    {it.recent && <span className="badge late">new</span>}
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </>
      )}
    </aside>
  );
}
