// Decision panel. The analyst ticks what the decision applies to (one set of boxes), chooses what to record (one list of
// outcomes, each saying what it would tolerate and what would still alert), gives their reason and presses the button.
// Nothing is saved without all three; the assistant only suggests settings. The button says why when it is not ready.
import { useRef, useState } from 'react';
import { api } from './api';
import { BENIGN, Outcomes } from './Outcomes';
import { LevelEditor, ScopeBoxes } from './Scope';
import type { Finding } from './types';
import { useScope } from './useScope';

const MIN_RATIONALE = 10;      // characters; the server insists on the same

export function DecisionPanel({ sessionId, finding, options, onDecided }: {
  sessionId: string;
  finding: Finding;
  options: Record<string, string>;
  onDecided: (message: string) => void;
}) {
  const scope = useScope(sessionId);
  const [decision, setDecision] = useState<string>('');
  const [rationale, setRationale] = useState('');
  const [expiresDays, setExpiresDays] = useState<number>(90);
  const [feed, setFeed] = useState<string>(finding.entity_dim === 'feed' ? finding.entity : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [recorded, setRecorded] = useState(false);
  const [suggested, setSuggested] = useState(false);
  const inFlight = useRef(false);          // a second click (or submit) while the first is still being saved does nothing

  const benign = BENIGN.includes(decision);
  const tickedFeed = scope.scope.find((s) => s.column === 'feed')?.value ?? '';
  const theFeed = tickedFeed || feed.trim();                 // a ticked feed wins; otherwise the one named by hand
  const problem = benign ? scope.result?.outcomes?.[decision]?.problem ?? null : null;

  // What stops the button, in words: it is never silently disabled.
  const reason = recorded ? null
    : !decision ? 'Choose what you want to record above: nothing is selected yet.'
    : benign && scope.scope.length === 0 ? 'Tick at least one thing the decision applies to.'
    : benign && (scope.pending || !scope.result) ? 'Working out what that would record…'
    : benign && decision !== 'benign_one_off' && !(Number(scope.level) > 0) ? 'Give the level that is still normal.'
    : problem ? problem
    : decision === 'data_quality' && !theFeed ? 'Tick the feed, or name it, so the problem is recorded against it.'
    : rationale.trim().length < MIN_RATIONALE
      ? `Say why in your own words (${Math.max(MIN_RATIONALE - rationale.trim().length, 0)} more characters).`
    : null;

  // The assistant suggests the settings (which feed, how long); the reason stays the analyst's.
  const suggest = async () => {
    setBusy(true);
    setError(null);
    try {
      const { draft } = await api.draft(sessionId, decision || null);
      if (draft.rule.feed) setFeed(draft.rule.feed);
      setExpiresDays(draft.rule.expires_days ?? 90);
      if (!decision) setDecision(draft.decision);
      setSuggested(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (inFlight.current || recorded || reason) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    const rule: Record<string, unknown> = { expires_days: expiresDays };
    if (benign) {
      Object.assign(rule, { scope: scope.scope, level: Number(scope.level), weekdays: scope.days.length ? scope.days : null,
        hours: scope.hours, level_kind: scope.result?.level_kind, per: scope.result?.per });
    }
    if (decision === 'escalate' || decision === 'data_quality') rule.scope = scope.scope.length ? scope.scope : null;
    if (decision === 'data_quality') rule.feed = theFeed;
    try {
      const outcome = await api.decide(sessionId, decision, rationale, rule, null);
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
      {scope.error && <p className="error-text" role="alert">{scope.error}</p>}
      <p className="muted small">Choose what to record. Each option says what it would tolerate and what would still alert;
        nothing is saved until you give your reason and press the button.
        {' '}<button className="secondary" onClick={suggest} disabled={busy || recorded}>Suggest settings with AI</button>
        {suggested && <span className="muted"> The assistant has suggested the settings; review them.</span>}</p>
      <ScopeBoxes s={scope} />
      <Outcomes sessionId={sessionId} options={options} decision={decision} scope={scope} feed={feed} disabled={recorded}
        onChoose={setDecision} />
      {scope.result && !problem && decision !== 'benign_one_off' && (!decision || benign) && (
        <LevelEditor s={{ ...scope, decision }} />
      )}
      {decision === 'data_quality' && !tickedFeed && (
        <label>Which feed was the problem on?<input value={feed} onChange={(e) => setFeed(e.target.value)} /></label>
      )}
      {decision && decision !== 'unsure' && decision !== 'escalate' && decision !== 'data_quality' && (
        <label>Expires after (days)
          <input type="number" min={1} max={365} value={expiresDays} onChange={(e) => setExpiresDays(Number(e.target.value))} />
        </label>
      )}
      <label className="block">{['escalate', 'data_quality', 'unsure'].includes(decision)
        ? 'Why are you recording this? (required, in your own words)' : 'Why is this fine? (required, in your own words)'}
        <textarea value={rationale} maxLength={2000} onChange={(e) => setRationale(e.target.value)}
          placeholder="What you know that the data cannot show: for example, this feed always arrives late on Mondays because the supplying team has a meeting." />
      </label>
      <p className="muted small">This is what the next analyst reads when they meet this rule. The assistant can suggest the
        settings, but only you know the reason, so it does not write this.</p>
      {error && <p className="error-text" role="alert">{error}</p>}
      <button onClick={save} disabled={busy || recorded || !!reason}>{recorded ? 'Decision recorded' : 'Record decision'}</button>
      {reason && <span className="why-not" role="status"> {reason}</span>}
    </section>
  );
}

