// Decision panel: the analyst chooses an outcome; the AI drafts the rule; the analyst edits and saves it.
// Nothing is saved without an explicit click and a rationale. Rules are always scoped, capped and expiring.
import { useRef, useState } from 'react';
import { api } from './api';
import { measureLabel, num } from './format';
import { NewNormalForm } from './NewNormalForm';
import { Outcomes } from './Outcomes';
import type { Finding, NewNormalValue, OutcomeExplained, RuleDraft } from './types';

const NEEDS_RULE = new Set(['benign_expected']);
const MIN_RATIONALE = 10;      // characters; the server insists on the same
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
  const [hours, setHours] = useState<number[] | null>(null);
  const [expiresDays, setExpiresDays] = useState<number>(90);
  const [feed, setFeed] = useState<string>(finding.entity_dim === 'feed' ? finding.entity : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [normal, setNormal] = useState<NewNormalValue | null>(null);
  const [recorded, setRecorded] = useState(false);
  const inFlight = useRef(false);          // a second click (or submit) while the first is still being saved does nothing

  const askDraft = async () => {
    setBusy(true);
    setError(null);
    try {
      const { draft: d } = await api.draft(sessionId, decision || null);
      setDraft(d);
      setDecision(d.decision);                  // the assistant suggests the settings; the reason is the analyst's
      setCeiling(d.rule.ceiling !== null ? String(d.rule.ceiling) : '');
      setWeekdays(d.rule.weekdays ?? []);
      setHours(d.rule.hours && d.rule.hours.length === 2 ? d.rule.hours : null);
      setExpiresDays(d.rule.expires_days ?? 90);
      if (d.rule.feed) setFeed(d.rule.feed);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const chooseOutcome = (key: string, rule: OutcomeExplained['rule']) => {
    setDecision(key);
    if (key === 'benign_expected') {
      setCeiling(rule.ceiling !== undefined ? String(rule.ceiling) : '');
      setWeekdays(rule.weekdays ?? []);
      setHours(rule.hours && rule.hours.length === 2 ? rule.hours : null);
    }
  };

  const save = async () => {
    if (inFlight.current || recorded) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    const rule: Record<string, unknown> = { expires_days: expiresDays };
    if (NEEDS_RULE.has(decision)) {
      Object.assign(rule, {
        action: finding.action !== '*' ? finding.action : null, measure: finding.measure, kind: finding.kind,
        ceiling: ceiling ? Number(ceiling) : null, weekdays: weekdays.length ? weekdays : null, hours,
      });
    }
    if (decision === 'data_quality') rule.feed = feed;
    if (decision === 'benign_new_normal' && normal) Object.assign(rule, normal);
    try {
      const outcome = await api.decide(sessionId, decision, rationale, rule, draft);
      const what = outcome.artefact ? ` Created ${String(outcome.artefact.kind ?? outcome.artefact.label ?? 'record')}.` : '';
      const closed = outcome.closure ? ' The whole incident is closed.' : '';
      setRecorded(true);
      onDecided(`Decision recorded.${what}${closed}`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return (
    <section className="panel decision">
      <h3>Decision</h3>
      <p className="muted small">Choose what to record. Each option says what it would tolerate and what would still alert;
        nothing is saved until you give your reason and press the button.
        {' '}<button className="secondary" onClick={askDraft} disabled={busy}>Suggest settings with AI</button></p>
      {NEEDS_RULE.has(decision) && (
        <fieldset className="rule">
          <legend>Known-behaviour rule for {finding.entity}</legend>
          <p className="muted small">Suppresses {measureLabel(finding.measure)} {finding.kind}s
            {finding.action !== '*' ? ` for ${finding.action}` : ''} up to the ceiling. Anything bigger still alerts.
            Observed: {num(finding.value)}.</p>
          <div className="form-row">
            <label>Ceiling<input type="number" required value={ceiling} onChange={(e) => setCeiling(e.target.value)} /></label>
            <span className="weekdays">Only on{hours ? ` (${String(hours[0]).padStart(2, '0')}:00-${String(hours[1]).padStart(2, '0')}:59)` : ''}
              {WEEKDAYS.map((d, i) => (
                <label key={d}><input type="checkbox" checked={weekdays.includes(i + 1)} onChange={(e) =>
                  setWeekdays(e.target.checked ? [...weekdays, i + 1] : weekdays.filter((w) => w !== i + 1))} />{d}</label>
              ))}
            </span>
          </div>
        </fieldset>
      )}
      <NewNormalForm sessionId={sessionId} active={decision === 'benign_new_normal'}
        onActivate={() => setDecision('benign_new_normal')} onChange={setNormal} />
      <Outcomes sessionId={sessionId} options={options} decision={decision} disabled={recorded}
        settings={{ ceiling, weekdays, hours, feed }} onChoose={chooseOutcome} />
      {decision === 'data_quality' && (
        <label>Feed<input value={feed} onChange={(e) => setFeed(e.target.value)} /></label>
      )}
      {decision && decision !== 'unsure' && decision !== 'escalate' && decision !== 'data_quality' && (
        <label>Expires after (days)
          <input type="number" min={1} max={365} value={expiresDays} onChange={(e) => setExpiresDays(Number(e.target.value))} />
        </label>
      )}
      <label className="block">{decision === 'escalate' || decision === 'data_quality' || decision === 'unsure'
        ? 'Why are you recording this? (required, in your own words)' : 'Why is this fine? (required, in your own words)'}
        <textarea value={rationale} maxLength={2000} onChange={(e) => setRationale(e.target.value)}
          placeholder="What you know that the data cannot show: for example, this feed always arrives late on Mondays because the supplying team has a meeting." />
      </label>
      <p className="muted small">This is what the next analyst reads when they meet this rule. The assistant can suggest the
        settings above, but only you know the reason, so it does not write this.</p>
      {draft && <p className="muted small">The settings were suggested by the assistant. Review them: you are the one deciding.</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
      <button onClick={save} disabled={busy || recorded || !decision || rationale.trim().length < MIN_RATIONALE || (NEEDS_RULE.has(decision) && !ceiling)
        || (decision === 'benign_new_normal' && !normal)}>
        {recorded ? 'Decision recorded' : 'Record decision'}
      </button>
    </section>
  );
}
