// One known behaviour (rule): what it tolerates, why the analyst said it was fine, where it came from and its history.
// Every list of rules (the graph's hover and side panel, the Rules table, the Closed view) links here.
import { useEffect, useState } from 'react';
import { api } from './api';
import { when } from './format';
import type { RuleDetail } from './types';

export function RulePage({ ruleId }: { ruleId: string }) {
  const [rule, setRule] = useState<RuleDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setRule(null);
    api.rule(ruleId).then(setRule).catch((e) => setError((e as Error).message));
  }, [ruleId]);

  const revoke = async () => {
    const reason = window.prompt(`Why revoke ${ruleId}?`);
    if (!reason) return;
    try {
      await api.revoke(ruleId, reason);
      setRule(await api.rule(ruleId));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!rule) return <p className="muted">Loading…</p>;
  const decision = rule.decision;
  return (
    <section className="rule-page">
      <a href="#/rules" className="link">← Known behaviours</a>
      <h1>{rule.summary ?? rule.rule_id}</h1>
      <p className="muted small">{rule.rule_id} · {rule.kind.replace(/_/g, ' ')} · {rule.status}
        {' · '}recorded by {rule.user}, {when(rule.created)}</p>
      <div className="panel">
        <h2>Why</h2>
        <p>{decision?.rationale ?? rule.reason ?? 'No reason was recorded.'}</p>
        {decision && <p className="muted small">{decision.decision.replace(/_/g, ' ')} · {decision.user}, {when(decision.created)}</p>}
      </div>
      <div className="panel">
        <h2>What it is about</h2>
        <ul>
          {(rule.nodes ?? []).map((n) => (
            <li key={n}><a href={`#/entity/${encodeURIComponent(n)}`} title="Its findings">{n.split(':').slice(1).join(':')}</a>
              {' '}<span className="muted small">{n.split(':')[0]} · <a href={`#/graph/${encodeURIComponent(n)}`}>graph</a></span></li>
          ))}
        </ul>
        {rule.incident_id && <p><a href={`#/incident/${rule.incident_id}`}>The incident it was recorded from</a></p>}
        {rule.body.valid_from !== undefined && rule.body.expires !== undefined && (
          <p className="muted small">Valid {when(String(rule.body.valid_from))} → {when(String(rule.body.expires))}.
            Rules expire so they are reviewed.</p>
        )}
      </div>
      {rule.history.length > 1 && (
        <div className="panel">
          <h2>History</h2>
          <ul className="small">{rule.history.map((h) => (
            <li key={h.version}>v{h.version} · {when(h.created)} · {h.user}{h.reason ? ` · ${h.reason}` : ''}</li>
          ))}</ul>
        </div>
      )}
      {rule.status === 'active' && <p><button className="secondary" onClick={revoke}>Revoke this rule</button></p>}
    </section>
  );
}
