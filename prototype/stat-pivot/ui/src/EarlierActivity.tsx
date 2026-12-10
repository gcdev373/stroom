// On an incident's own page: the earlier activity by the same person that sits behind it. It is not part of the incident
// (so a decision on the incident does not cover it) until the analyst ticks it in; each group is one tick.
import { useState } from 'react';
import { api } from './api';
import { findingSummary, findingTitle, when } from './format';
import type { Finding, IncidentBackground } from './types';

const asFinding = (f: unknown) => f as Finding;
const day = (iso: string) => when(iso).split(',').slice(0, 2).join(',');

export function EarlierActivity({ incidentId, groups, onChanged }: {
  incidentId: string; groups: IncidentBackground[]; onChanged: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [want, setWant] = useState<Record<string, boolean>>({});          // chosen just now, until the server agrees
  const [error, setError] = useState<string | null>(null);
  const [shown, setShown] = useState<Set<string>>(new Set());
  if (groups.length === 0) return null;
  const flip = async (key: string, on: boolean) => {
    setBusy(key); setError(null); setWant((w) => ({ ...w, [key]: on }));
    try { await api.setBackground(incidentId, key, on); await onChanged(); } catch (e) { setError((e as Error).message); }
    finally { setBusy(null); setWant((w) => { const { [key]: _gone, ...rest } = w; return rest; }); }
  };
  const toggle = (key: string) => setShown((now) => { const next = new Set(now); if (next.has(key)) next.delete(key); else next.add(key); return next; });
  return (
    <section className="panel earlier" aria-label="Earlier activity by the same person">
      <h3>Earlier activity <span className="muted small">by the same person: important context, not part of this incident until you add it</span></h3>
      {error && <p className="error-text" role="alert">{error}</p>}
      {groups.map((g) => {
        const added = want[g.key] ?? g.added;
        return (
        <div key={g.key} className={`background ${added ? 'added' : ''}`}>
          <label>
            <input type="checkbox" checked={added} disabled={busy === g.key || g.closed === g.count}
              onChange={(e) => void flip(g.key, e.target.checked)} />
            <strong>{g.label}</strong>
            <span className="muted small"> · {g.count} finding{g.count === 1 ? '' : 's'}, {day(g.first)} to {day(g.last)}
              {g.closed > 0 ? ` · ${g.closed} closed` : ''}</span>
          </label>
          <p className="muted small">{added ? 'Part of this incident: a decision on it covers these too.'
            : 'Not part of this incident. Tick to add all of these to it.'}{' '}
            <button type="button" className="link" onClick={() => toggle(g.key)}>{shown.has(g.key) ? 'hide' : 'show'} the findings</button></p>
          {shown.has(g.key) && (
            <ul>{g.findings.map((f) => (
              <li key={f.finding_id} className="finding-line"><span className="when-col">{when(f.bucket)}</span>
                <a href={`#/incident/${incidentId}/finding/${f.finding_id}`}>{findingTitle(asFinding(f))}</a>
                <span className="muted small"> · {findingSummary(asFinding(f))}</span></li>
            ))}</ul>
          )}
        </div>
        );
      })}
    </section>
  );
}
