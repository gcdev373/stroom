// Source health and known-behaviour rules views.
import { useEffect, useState } from 'react';
import { api } from './api';
import { num, when } from './format';
import type { HealthPeriod, Rule } from './types';

export { FindingsList } from './FindingsList';

export function SourceHealth() {
  const [periods, setPeriods] = useState<HealthPeriod[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.sourceHealth().then((h) => setPeriods(h.periods)).catch((e) => setError((e as Error).message)); }, []);
  return (
    <section>
      <h1>Source health</h1>
      <p className="muted">Each feed is an entity in the world model with its own baseline. These are the periods when we
        could not fully see. Findings that depend on these feeds at these times are marked <em>source degraded</em>.</p>
      {error && <p className="error-text" role="alert">{error}</p>}
      <table>
        <thead><tr><th>Feed</th><th>Status</th><th>From</th><th>To</th><th>Hours</th></tr></thead>
        <tbody>
          {periods?.map((p, i) => (
            <tr key={i}><td>{p.feed}</td><td><span className={`badge ${p.status}`}>{p.status}</span></td>
              <td>{when(p.start)}</td><td>{when(p.end)}</td><td>{p.hours}</td></tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function scopeText(rule: Rule): string {
  const scope = (rule.body.scope as { column: string; value: string }[] | undefined) ?? [];
  return scope.map((s) => `${s.column.replace('_', ' ')} ${s.value}`).join(' on ');
}

export function Rules() {
  const [rules, setRules] = useState<Rule[] | null>(null);
  const [showRevoked, setShowRevoked] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = () => api.rules(showRevoked).then(setRules).catch((e) => setError((e as Error).message));
  useEffect(() => { load(); }, [showRevoked]); // eslint-disable-line react-hooks/exhaustive-deps

  const revoke = async (rule: Rule) => {
    const reason = window.prompt(`Why revoke ${rule.rule_id}?`);
    if (!reason) return;
    try {
      await api.revoke(rule.rule_id, reason);
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <section>
      <header className="list-head">
        <h1>Known behaviours and baseline changes</h1>
        <label><input type="checkbox" checked={showRevoked} onChange={(e) => setShowRevoked(e.target.checked)} /> show revoked</label>
      </header>
      <p className="muted">Created from triage decisions. Every rule is scoped, capped and expires. Changes apply on the next trawl.</p>
      {error && <p className="error-text" role="alert">{error}</p>}
      <table>
        <thead><tr><th>Rule</th><th>Kind</th><th>Scope</th><th>Ceiling</th><th>Valid</th><th>By</th><th>Why</th><th /></tr></thead>
        <tbody>
          {rules?.map((r) => (
            <tr key={r.rule_id} className={r.status}>
              <td><a href={`#/rules/${r.rule_id}`} title="Open this rule">{r.rule_id}</a> v{r.version}</td>
              <td>{r.kind.replace('_', ' ')}</td>
              <td>{(r.nodes ?? []).length > 0
                ? (r.nodes ?? []).map((n, i) => (
                  <span key={n}>{i > 0 ? ' on ' : ''}<a href={`#/graph/${encodeURIComponent(n)}`} title="Show it in the graph">{n.split(':').slice(1).join(':')}</a></span>))
                : <>{String(r.body.entity_dim)}={String(r.body.entity)}</>}
                {r.body.action ? ` · ${String(r.body.action)}` : ''}{r.body.measure ? ` · ${String(r.body.measure)}` : ''}</td>
              <td>{r.body.ceiling !== undefined ? num(Number(r.body.ceiling)) : '-'}</td>
              <td>{r.kind === 'new_normal'
                ? `${scopeText(r)} · up to ${num(Number(r.body.level))}/day${r.body.hours ? ` · ${String((r.body.hours as number[])[0]).padStart(2, '0')}:00-${String((r.body.hours as number[])[1]).padStart(2, '0')}:59` : ''}${Array.isArray(r.body.weekdays) ? ` · ${(r.body.weekdays as number[]).map((d) => 'MTWTFSS'[d - 1]).join('')}` : ''} · until ${when(String(r.body.expires))}`
                : r.kind === 'system_live'
                ? `live from ${when(String(r.body.start))}${Array.isArray(r.body.expected_actions) ? ` · sends ${(r.body.expected_actions as string[]).join(', ')}` : ''}`
                : `${when(String(r.body.valid_from))} → ${when(String(r.body.expires))}`}</td>
              <td>{r.user}</td>
              <td>{r.reason}</td>
              <td>{r.status === 'active' ? <button className="link" onClick={() => revoke(r)}>Revoke</button> : r.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
