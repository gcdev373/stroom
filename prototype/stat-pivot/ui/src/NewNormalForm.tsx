// "The new normal": what the behaviour is about, when it applies and how much is still normal. The assistant
// recommends one of the candidates the system worked out from the events; the analyst confirms or changes it.
import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { duration } from './format';
import type { NewNormalCandidate, NewNormalOptions, NewNormalValue } from './types';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const WINDOW_NAMES: Record<string, string> = {
  working_hours: 'Working hours', observed: 'The hours it was seen', all: 'At any time',
};

const DAY_NAMES = ['Mondays', 'Tuesdays', 'Wednesdays', 'Thursdays', 'Fridays', 'Saturdays', 'Sundays'];

/** When a window applies, in words: "on Mondays, 08:00-17:59", "at any time". */
function whenText(w: { weekdays: number[] | null; hours: number[] | null }): string {
  const days = w.weekdays && w.weekdays.length < 7 ? `on ${w.weekdays.map((d) => DAY_NAMES[d - 1]).join(', ')}` : '';
  const hours = w.hours ? `${String(w.hours[0]).padStart(2, '0')}:00-${String(w.hours[1]).padStart(2, '0')}:59` : '';
  return [days, hours].filter(Boolean).join(', ') || 'at any time';
}

/** What an option tolerates, in words: who or what, how much, when, and what would still alert. */
function Tolerates({ c, window }: { c: NewNormalCandidate; window: string }) {
  const w = c.windows[window];
  const how = c.level_kind === 'delay' ? <>arriving up to <strong>{duration(w.level)} late</strong></>
    : c.level_kind === 'floor' ? <>sending as few as <strong>{w.level.toLocaleString()} events</strong> a {c.per}</>
    : <>doing up to <strong>{w.level.toLocaleString()} {c.unit} a day</strong></>;
  return (
    <span className="tolerates small">
      <strong>Tolerated:</strong> {c.tolerated} {how}, {whenText(w)}.
      <br /><strong>Still alerts:</strong> anything {c.level_kind === 'floor' ? 'below' : 'above'} that, and {c.still_alerts}.
    </span>
  );
}

export function NewNormalForm({ sessionId, active, onActivate, onChange }: {
  sessionId: string;
  /** The analyst has chosen "the new normal" as the outcome; until then the options are shown but nothing is emitted. */
  active: boolean;
  onActivate: () => void;
  onChange: (value: NewNormalValue | null) => void;
}) {
  const [options, setOptions] = useState<NewNormalOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pick, setPick] = useState(0);
  const [window, setWindow] = useState('all');
  const [level, setLevel] = useState('');
  const [days, setDays] = useState<number[]>([]);
  const [hours, setHours] = useState<[number, number] | null>(null);
  const [preview, setPreview] = useState<NewNormalOptions['preview']>(null);
  const touched = useRef(false);                 // the analyst has picked something: the model's advice must not move it

  const choose = (opts: NewNormalOptions, index: number, win: string) => {
    const c = opts.candidates[index];
    const w = c.windows[win];
    setPick(index); setWindow(win); setLevel(String(w.level)); setDays(w.weekdays ?? []);
    setHours(w.hours ? [w.hours[0], w.hours[1]] : null);
  };

  // The options come back at once (no model call). The engine's own recommendation arrives afterwards and replaces
  // the rule-based one, unless the analyst has already chosen.
  useEffect(() => {
    let cancelled = false;
    touched.current = false;
    api.newNormal(sessionId, true).then((o) => {
      if (cancelled) return;
      setOptions(o); setPreview(o.preview);
      if (o.advice.choice >= 0) choose(o, o.advice.choice, o.advice.window);
      api.newNormal(sessionId).then((full) => {
        if (cancelled) return;
        setOptions((now) => (now ? { ...now, advice: full.advice, engine: full.engine } : full));
        if (!touched.current && full.advice.choice >= 0) choose(full, full.advice.choice, full.advice.window);
      }).catch(() => undefined);
    }).catch((e) => !cancelled && setError((e as Error).message));
    return () => { cancelled = true; };
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  const candidate = options?.candidates[pick];
  useEffect(() => {
    if (!active || !candidate || !level || Number(level) <= 0) { onChange(null); return; }
    onChange({ scope: candidate.scope, level: Number(level), weekdays: days.length ? days : null, hours,
      level_kind: candidate.level_kind });
    const timer = setTimeout(() => {
      api.newNormalPreview(sessionId, candidate.scope, days.length ? days : null, hours, Number(level))
        .then(setPreview).catch(() => setPreview(null));
    }, 300);
    return () => clearTimeout(timer);
  }, [active, candidate, level, days, hours]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!options) return <p className="muted">Working out what this could be the new normal of…</p>;
  if (!candidate) return active ? <p className="muted">{options.advice.reason}</p> : null;       // nothing to offer: say nothing
  const { advice } = options;
  const select = (i: number) => { touched.current = true; onActivate(); choose(options, i, options.candidates[i].window); };
  return (
    <fieldset className={`rule new-normal ${active ? 'active' : ''}`}>
      <legend>If this is the new normal: what of?</legend>
      <p className="muted small">Pick the narrowest thing that explains the activity. "Host" can mean the person's machine or the
        server, so each option says which, what it would tolerate, and what would still alert.</p>
      {advice.question && <p className="question" role="note">{advice.question}</p>}
      <div className="candidates" role="radiogroup" aria-label="What the new normal is about">
        {options.candidates.map((c, i) => (
          <label key={c.label} className={active && i === pick ? 'chosen' : ''}>
            <input type="radio" name="scope" checked={active && i === pick} onChange={() => select(i)} />
            <span>
              <strong>{c.label}</strong>{' '}
              <span className="muted small">{(c.share * 100).toFixed(0)}% of the activity</span>
              {i === advice.choice && <span className="badge source">suggested</span>}
              <br /><span className="small">{c.why}</span>
              <br /><Tolerates c={c} window={active && i === pick ? window : c.window} />
            </span>
          </label>
        ))}
      </div>
      {i_reason(advice, candidate, options)}
      {active && (
        <>
          <div className="form-row">
            <label>When
              <select value={window} onChange={(e) => choose(options, pick, e.target.value)}>
                {Object.keys(candidate.windows).map((w) => (
                  <option key={w} value={w}>{WINDOW_NAMES[w]} ({(candidate.windows[w].covers * 100).toFixed(0)}% of this activity)</option>
                ))}
              </select>
            </label>
            <label>{candidate.level_kind === 'delay' ? 'Longest delay that is still normal (seconds)'
              : candidate.level_kind === 'floor' ? `Fewest events per ${candidate.per} that is still normal`
              : `Most ${candidate.unit} per day that are still normal`}
              <input type="number" min={1} value={level} onChange={(e) => setLevel(e.target.value)} />
            </label>
          </div>
          <p className="muted small">{candidate.level_kind === 'delay'
            ? `Default level: the longest delay seen (${duration(candidate.observed_per_day)}) plus ${Math.round(options.margin * 100)}%. A later arrival still alerts.`
            : candidate.level_kind === 'floor'
            ? `Default level: the lowest volume seen (${candidate.observed_per_day.toLocaleString()}) less ${Math.round(options.margin * 100)}%. Anything lower still alerts.`
            : `Default level: the busiest day seen here (${candidate.observed_per_day} ${candidate.unit}) plus ${Math.round(options.margin * 100)}%. Anything above it still alerts.`}
            {' '}Applies on{' '}
            {DAYS.map((d, i) => (
              <label key={d} className="day"><input type="checkbox" checked={days.includes(i + 1)} onChange={(e) =>
                setDays(e.target.checked ? [...days, i + 1].sort() : days.filter((x) => x !== i + 1))} />{d}</label>
            ))}
            {hours && <> between {String(hours[0]).padStart(2, '0')}:00 and {String(hours[1]).padStart(2, '0')}:59</>}
          </p>
          {preview && (
            <p className="muted small">{preview.feed
              ? `Over the previous ${preview.days} days the feed was like this ${preview.events} time(s) inside this window, on ${preview.active_days} day(s)${preview.days_over_level > 0 ? `; ${preview.days_over_level} of them went beyond this level: consider changing it.` : '.'}`
              : <>Over the previous {preview.days} days this would have covered {preview.events} events on{' '}
              {preview.active_days} days; the busiest was {preview.busiest_day}
              {preview.days_over_level > 0 ? `, and ${preview.days_over_level} day(s) were above this level: consider raising it.` : '.'}</>}</p>
          )}
        </>
      )}
    </fieldset>
  );
}

/** The recommendation's reason, once, under the options (not repeated on every option). */
function i_reason(advice: NewNormalOptions['advice'], candidate: NewNormalCandidate, options: NewNormalOptions) {
  const chosen = options.candidates[advice.choice] ?? candidate;
  return advice.reason ? <p className="advice small"><strong>Why {chosen.label}:</strong> {advice.reason}</p> : null;
}
