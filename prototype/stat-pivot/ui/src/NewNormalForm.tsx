// "The new normal": what the behaviour is about, when it applies and how much is still normal. The assistant
// recommends one of the candidates the system worked out from the events; the analyst confirms or changes it.
import { useEffect, useState } from 'react';
import { api } from './api';
import type { NewNormalOptions, NewNormalValue } from './types';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const WINDOW_NAMES: Record<string, string> = {
  working_hours: 'Working hours', observed: 'The hours it was seen', all: 'At any time',
};

export function NewNormalForm({ sessionId, onChange, onAdvice }: {
  sessionId: string;
  onChange: (value: NewNormalValue | null) => void;
  onAdvice: (rationale: string) => void;
}) {
  const [options, setOptions] = useState<NewNormalOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pick, setPick] = useState(0);
  const [window, setWindow] = useState('all');
  const [level, setLevel] = useState('');
  const [days, setDays] = useState<number[]>([]);
  const [hours, setHours] = useState<[number, number] | null>(null);
  const [preview, setPreview] = useState<NewNormalOptions['preview']>(null);

  const choose = (opts: NewNormalOptions, index: number, win: string) => {
    const c = opts.candidates[index];
    const w = c.windows[win];
    setPick(index); setWindow(win); setLevel(String(w.level)); setDays(w.weekdays ?? []);
    setHours(w.hours ? [w.hours[0], w.hours[1]] : null);
  };

  useEffect(() => {
    api.newNormal(sessionId).then((o) => {
      setOptions(o);
      setPreview(o.preview);
      if (o.advice.choice >= 0) { choose(o, o.advice.choice, o.advice.window); onAdvice(o.advice.rationale); }
    }).catch((e) => setError((e as Error).message));
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  const candidate = options?.candidates[pick];
  useEffect(() => {
    if (!candidate || !level || Number(level) <= 0) { onChange(null); return; }
    onChange({ scope: candidate.scope, level: Number(level), weekdays: days.length ? days : null, hours });
    const timer = setTimeout(() => {
      api.newNormalPreview(sessionId, candidate.scope, days.length ? days : null, hours, Number(level))
        .then(setPreview).catch(() => setPreview(null));
    }, 300);
    return () => clearTimeout(timer);
  }, [candidate, level, days, hours]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!options) return <p className="muted">Working out what this could be the new normal of…</p>;
  if (!candidate) return <p className="muted">{options.advice.reason}</p>;
  const { advice } = options;
  return (
    <fieldset className="rule new-normal">
      <legend>The new normal</legend>
      <p className="advice"><strong>Suggested: {candidate.label}.</strong> {advice.reason}</p>
      {advice.question && <p className="question" role="note">{advice.question}</p>}
      <p className="muted small">What is this the new normal <em>of</em>? "Host" can mean the person's machine or the
        server, so each choice says which. Narrower is safer: it leaves everyone else's behaviour watched.</p>
      <div className="candidates" role="radiogroup" aria-label="What the new normal is about">
        {options.candidates.map((c, i) => (
          <label key={c.label} className={i === pick ? 'chosen' : ''}>
            <input type="radio" name="scope" checked={i === pick} onChange={() => choose(options, i, c.window)} />
            <span><strong>{c.label}</strong> <span className="muted small">{(c.share * 100).toFixed(0)}% of the activity</span>
              <br /><span className="small">{c.why}</span></span>
          </label>
        ))}
      </div>
      <div className="form-row">
        <label>When
          <select value={window} onChange={(e) => choose(options, pick, e.target.value)}>
            {Object.keys(candidate.windows).map((w) => (
              <option key={w} value={w}>{WINDOW_NAMES[w]} ({(candidate.windows[w].covers * 100).toFixed(0)}% of this activity)</option>
            ))}
          </select>
        </label>
        <label>Most per day that is still normal
          <input type="number" min={1} value={level} onChange={(e) => setLevel(e.target.value)} />
        </label>
      </div>
      <p className="muted small">Default level: the busiest day seen here ({candidate.observed_per_day}) plus{' '}
        {Math.round(options.margin * 100)}%. Anything above it still alerts.
        {' '}Applies on{' '}
        {DAYS.map((d, i) => (
          <label key={d} className="day"><input type="checkbox" checked={days.includes(i + 1)} onChange={(e) =>
            setDays(e.target.checked ? [...days, i + 1].sort() : days.filter((x) => x !== i + 1))} />{d}</label>
        ))}
        {hours && <> between {String(hours[0]).padStart(2, '0')}:00 and {String(hours[1]).padStart(2, '0')}:59</>}
      </p>
      {preview && (
        <p className="muted small">Over the previous {preview.days} days this would have covered {preview.events} events on{' '}
          {preview.active_days} days; the busiest was {preview.busiest_day}
          {preview.days_over_level > 0 ? `, and ${preview.days_over_level} day(s) were above this level: consider raising it.` : '.'}</p>
      )}
    </fieldset>
  );
}
