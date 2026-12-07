// The outcomes other than "the new normal", presented the same way: each says what it would record, what it would
// tolerate and what would still alert, from the start (no need to ask the assistant first). The sentences come from the
// server, in the same grammar as the new normal's, and the chosen one updates as the analyst changes its settings.
import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { Tolerates } from './NewNormalForm';
import type { OutcomeExplained } from './types';

export interface OutcomeSettings { ceiling: string; weekdays: number[]; hours: number[] | null; feed: string }

/** The rule the settings describe, in the shape the server explains. */
function ruleOf(decision: string, s: OutcomeSettings): Record<string, unknown> {
  if (decision === 'benign_expected') {
    return { ceiling: s.ceiling ? Number(s.ceiling) : null, weekdays: s.weekdays.length ? s.weekdays : null, hours: s.hours };
  }
  if (decision === 'data_quality') return { feed: s.feed || null };
  return {};
}

export function Outcomes({ sessionId, options, decision, settings, disabled, onChoose }: {
  sessionId: string;
  /** Every outcome the server offers, with its label; the new normal has its own panel and is left out here. */
  options: Record<string, string>;
  decision: string;
  settings: OutcomeSettings;
  disabled: boolean;
  /** The analyst chose one; ``rule`` carries the defaults it starts from (a ceiling, working hours). */
  onChoose: (decision: string, rule: OutcomeExplained['rule']) => void;
}) {
  const keys = Object.keys(options).filter((k) => k !== 'benign_new_normal');
  const [defaults, setDefaults] = useState<Record<string, OutcomeExplained>>({});
  const [live, setLive] = useState<OutcomeExplained | null>(null);
  const latest = useRef(0);

  useEffect(() => {
    keys.forEach((k) => api.explainOutcome(sessionId, k, {})
      .then((x) => setDefaults((d) => ({ ...d, [k]: x }))).catch(() => undefined));
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  const wanted = JSON.stringify(ruleOf(decision, settings));
  useEffect(() => {
    if (!keys.includes(decision)) { setLive(null); return; }
    const mine = ++latest.current;
    const timer = setTimeout(() => {
      api.explainOutcome(sessionId, decision, JSON.parse(wanted))
        .then((x) => { if (mine === latest.current) setLive(x); }).catch(() => undefined);
    }, 250);
    return () => clearTimeout(timer);
  }, [sessionId, decision, wanted]); // eslint-disable-line react-hooks/exhaustive-deps

  const choose = async (key: string) => {
    const known = defaults[key] ?? await api.explainOutcome(sessionId, key, {}).catch(() => null);
    onChoose(key, known?.rule ?? {});
  };

  return (
    <fieldset className="rule outcomes">
      <legend>Or something other than the new normal</legend>
      <div className="candidates" role="radiogroup" aria-label="Other outcomes">
        {keys.map((k) => {
          const on = decision === k;
          const said = on ? (live ?? defaults[k]) : defaults[k];
          return (
            <label key={k} className={on ? 'chosen' : ''}>
              <input type="radio" name="outcome" checked={on} disabled={disabled} onChange={() => void choose(k)} />
              <span>
                <strong>{options[k]}</strong>
                {said && <><br /><Tolerates tolerated={said.tolerated} stillAlerts={said.still_alerts} /></>}
              </span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
