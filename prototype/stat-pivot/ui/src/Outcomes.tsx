// The six outcomes, one radio each, in one list. The three benign ones (the new normal, expected behaviour, a one-off)
// take their sentences from the ONE set of ticked dimensions, so they all follow the tick boxes; the other three (data
// quality, escalate, not sure) are about the finding's own source or entity and are explained by the server. Every
// outcome says what it would tolerate and what would still alert, and why it cannot be recorded when it cannot.
import { useEffect, useState } from 'react';
import { api } from './api';
import { Tolerates } from './Scope';
import type { OutcomeExplained } from './types';
import type { ScopeState } from './useScope';

export const BENIGN = ['benign_new_normal', 'benign_expected', 'benign_one_off'];

export interface Said { tolerated: string; still_alerts: string; problem?: string | null }

export function Outcomes({ sessionId, options, decision, scope, feed, disabled, onChoose }: {
  sessionId: string;
  /** Every outcome the server offers, in order, with its label. */
  options: Record<string, string>;
  decision: string;
  scope: ScopeState;
  /** The feed named for a data-quality outcome, which changes what it says. */
  feed: string;
  disabled: boolean;
  onChoose: (decision: string) => void;
}) {
  const [others, setOthers] = useState<Record<string, OutcomeExplained>>({});
  const keys = Object.keys(options);

  useEffect(() => {
    keys.filter((k) => !BENIGN.includes(k)).forEach((k) => {
      const rule = k === 'data_quality' && feed ? { feed } : {};
      api.explainOutcome(sessionId, k, rule).then((x) => setOthers((o) => ({ ...o, [k]: x }))).catch(() => undefined);
    });
  }, [sessionId, feed]); // eslint-disable-line react-hooks/exhaustive-deps

  // With something ticked, every outcome is said for the ticked things (the server works it out). With nothing ticked
  // only the benign ones need an answer; the rest fall back to the finding's own entity or feed.
  const said = (k: string): Said | null => {
    if (scope.scope.length === 0 && BENIGN.includes(k)) {
      return { tolerated: 'nothing yet', still_alerts: 'everything', problem: 'Tick at least one thing above.' };
    }
    if (scope.scope.length > 0 && scope.result?.outcomes?.[k]) {
      const own = scope.result.outcomes[k];
      return k === 'data_quality' && own.problem && feed ? others[k] ?? own : own;      // a feed named by hand is enough
    }
    return others[k] ?? null;
  };

  return (
    <fieldset className={`rule outcomes ${decision === '' ? 'needs-choice' : ''}`}>
      <legend>What do you want to record? (required)</legend>
      {decision === '' && <p className="choose-prompt" role="status">Nothing is selected yet. Choose one of these to continue.</p>}
      <div className="candidates" role="radiogroup" aria-label="Outcome">
        {keys.map((k) => {
          const on = decision === k;
          const s = said(k);
          const blocked = !!s?.problem;
          return (
            <label key={k} className={`${on ? 'chosen' : ''} ${blocked ? 'blocked' : ''}`}>
              <input type="radio" name="outcome" checked={on} disabled={disabled} onChange={() => onChoose(k)} />
              <span>
                <strong>{options[k]}</strong>
                {s
                  ? <><br /><Tolerates tolerated={s.tolerated} stillAlerts={s.still_alerts} />
                      {blocked && <><br /><span className="small warn">{s.problem}</span></>}</>
                  : BENIGN.includes(k) && <><br /><span className="muted small">Working out what that would record…</span></>}
              </span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
