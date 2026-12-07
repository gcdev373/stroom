// Incidents closed by a decision: who closed them, why, and exactly what was recorded (what the new normal is about,
// the level and the hours). A closure rests on its rule, so one whose rule was revoked is shown as reopened.
import { useEffect, useState } from 'react';
import { api } from './api';
import { when } from './format';
import type { ClosedIncident } from './types';

export function Closed() {
  const [items, setItems] = useState<ClosedIncident[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.closed().then(setItems).catch((e) => setError((e as Error).message)); }, []);
  return (
    <section>
      <h1>Closed</h1>
      <p className="muted">A benign decision closes the whole incident and records what the behaviour is the normal of. It
        reopens if the rule is revoked or expires, or if the activity goes above the declared level.</p>
      {error && <p className="error-text" role="alert">{error}</p>}
      {items === null && !error && <p className="muted">Loading…</p>}
      {items?.length === 0 && <p className="muted">Nothing has been closed yet.</p>}
      {items?.map((c) => (
        <article key={c.closure_id} className={`panel closed-item ${c.active ? '' : 'reopened'}`}>
          <div>
            <h2>{c.headline ?? `Incident ${c.incident_id}`}</h2>
            {c.summary && <p><strong>{c.summary}</strong></p>}
            {c.rationale && <p className="muted small">{c.rationale}</p>}
            <p className="muted small">{c.decision.replace(/_/g, ' ')} by {c.user}, {when(c.created)} · {c.finding_ids.length} finding{c.finding_ids.length === 1 ? '' : 's'}
              {c.rule_id && <> · <a href={`#/rules/${c.rule_id}`}>{c.rule_id}</a></>}</p>
          </div>
          <div>
            {c.active
              ? <span className="badge source">closed</span>
              : <span className="badge degraded" title="The rule behind this closure was revoked or has expired">reopened</span>}
            {c.headline && <p><a href={`#/incident/${c.incident_id}`}>Open</a></p>}
          </div>
        </article>
      ))}
    </section>
  );
}
