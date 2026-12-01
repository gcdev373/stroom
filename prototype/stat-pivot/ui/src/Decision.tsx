// Decision panel: the analyst chooses an outcome; the AI drafts the rule; the analyst edits and saves it.
// Nothing is saved without an explicit click and a rationale. Rules are always scoped, capped and expiring.
import { useState } from 'react';
import { api } from './api';
import { measureLabel, num } from './format';
import type { Finding, RuleDraft } from './types';

const NEEDS_RULE = new Set(['benign_expected']);
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

export function DecisionPanel({ sessionId, finding, options, onDecided }: {
  sessionId: string;
  finding: Finding;
  options: Record<string, string>;
  onDecided: (message: string) => void;
}) {
  const [decision, setDecision] = useState<string>('');
  const [rationale, setRationale] = useState('');
  const [draft, setDraft] = useState<RuleDraft | null>(null);
  const [ceiling, setCeiling] = useState<string>('');
  const [weekdays, setWeekdays] = useState<number[]>([]);
  const [expiresDays, setExpiresDays] = useState<number>(90);
  const [feed, setFeed] = useState<string>(finding.entity_dim === 'feed' ? finding.entity : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const askDraft = async () => {
    setBusy(true);
    setError(null);
    try {
      const { draft: d } = await api.draft(sessionId, decision || null);
      setDraft(d);
      setDecision(d.decision);
      setRationale(d.rationale);
      setCeiling(d.rule.ceiling !== null ? String(d.rule.ceiling) : '');
      setWeekdays(d.rule.weekdays ?? []);
      setExpiresDays(d.rule.expires_days ?? 90);
      if (d.rule.feed) setFeed(d.rule.feed);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    const rule: Record<string, unknown> = { expires_days: expiresDays };
    if (NEEDS_RULE.has(decision)) {
      Object.assign(rule, {
        action: finding.action !== '*' ? finding.action : null, measure: finding.measure, kind: finding.kind,
        ceiling: ceiling ? Number(ceiling) : null, weekdays: weekdays.length ? weekdays : null,
      });
    }
    if (decision === 'data_quality') rule.feed = feed;
    try {
      const outcome = await api.decide(sessionId, decision, rationale, rule, draft);
      const what = outcome.artefact ? ` Created ${String(outcome.artefact.kind ?? outcome.artefact.label ?? 'record')}.` : '';
      onDecided(`Decision recorded.${what} It takes effect on the next trawl.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel decision">
      <h3>Decision</h3>
      <div className="form-row">
        <label>Outcome
          <select value={decision} onChange={(e) => setDecision(e.target.value)}>
            <option value="">Choose…</option>
            {Object.entries(options).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <button className="secondary" onClick={askDraft} disabled={busy}>Draft with AI</button>
      </div>
      {NEEDS_RULE.has(decision) && (
        <fieldset className="rule">
          <legend>Known-behaviour rule for {finding.entity}</legend>
          <p className="muted small">Suppresses {measureLabel(finding.measure)} {finding.kind}s
            {finding.action !== '*' ? ` for ${finding.action}` : ''} up to the ceiling. Anything bigger still alerts.
            Observed: {num(finding.value)}.</p>
          <div className="form-row">
            <label>Ceiling<input type="number" required value={ceiling} onChange={(e) => setCeiling(e.target.value)} /></label>
            <span className="weekdays">Only on
              {WEEKDAYS.map((d, i) => (
                <label key={d}><input type="checkbox" checked={weekdays.includes(i + 1)} onChange={(e) =>
                  setWeekdays(e.target.checked ? [...weekdays, i + 1] : weekdays.filter((w) => w !== i + 1))} />{d}</label>
              ))}
            </span>
          </div>
        </fieldset>
      )}
      {decision === 'data_quality' && (
        <label>Feed<input value={feed} onChange={(e) => setFeed(e.target.value)} /></label>
      )}
      {decision && decision !== 'unsure' && decision !== 'escalate' && decision !== 'data_quality' && (
        <label>Expires after (days)
          <input type="number" min={1} max={365} value={expiresDays} onChange={(e) => setExpiresDays(Number(e.target.value))} />
        </label>
      )}
      <label className="block">Rationale (required)
        <textarea value={rationale} maxLength={2000} onChange={(e) => setRationale(e.target.value)} />
      </label>
      {draft && <p className="muted small">Drafted by the assistant. Review it: you are the one deciding.</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
      <button onClick={save} disabled={busy || !decision || !rationale.trim() || (NEEDS_RULE.has(decision) && !ceiling)}>
        Record decision
      </button>
    </section>
  );
}
