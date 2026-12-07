// "The new normal": what the behaviour is by, from and against, when it applies and how much is still normal.
// The system works out the suggestions from the events and the assistant recommends one; choosing it ticks the
// dimensions it is about (the user, their machine, the application...). The analyst can tick or untick any of them, and
// the sentence saying what is tolerated, and what would still alert, is worked out afresh on the server each time, so
// the wording is never the page's guess. Nothing is recorded until they give their reason and press the button.
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from './api';
import { duration } from './format';
import type { NewNormalDimension, NewNormalEvaluation, NewNormalOptions, NewNormalValue } from './types';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const WINDOW_NAMES: Record<string, string> = {
  working_hours: 'Working hours', observed: 'The hours it was seen', all: 'At any time',
};

/** The two sentences every option carries: what would be tolerated and what would still alert. */
export function Tolerates({ tolerated, stillAlerts }: { tolerated: string; stillAlerts: string }) {
  return (
    <span className="tolerates small">
      <strong>Tolerated:</strong> {tolerated}.
      <br /><strong>Still alerts:</strong> {stillAlerts}.
    </span>
  );
}

const sameSet = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));

export function NewNormalForm({ sessionId, active, onActivate, onChange }: {
  sessionId: string;
  /** The analyst has chosen "the new normal" as the outcome; until then the options are shown but nothing is emitted. */
  active: boolean;
  onActivate: () => void;
  onChange: (value: NewNormalValue | null) => void;
}) {
  const [options, setOptions] = useState<NewNormalOptions | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ticked, setTicked] = useState<string[]>([]);
  const [window, setWindow] = useState('all');
  const [level, setLevel] = useState('');
  const [days, setDays] = useState<number[]>([]);
  const [hours, setHours] = useState<[number, number] | null>(null);
  const [custom, setCustom] = useState(false);          // the analyst has typed their own level, days or hours
  const [result, setResult] = useState<NewNormalEvaluation | null>(null);
  const [pending, setPending] = useState(false);
  const touched = useRef(false);                          // the analyst has chosen: the model's advice must not move it
  const latest = useRef(0);

  // Every dimension the analyst can tick: what the activity was by, from and against, plus anything a suggestion names.
  const dimensions = useMemo<NewNormalDimension[]>(() => {
    if (!options) return [];
    const out = [...options.dimensions];
    options.candidates.forEach((c) => c.scope.forEach((item) => {
      if (!out.some((d) => d.column === item.column)) {
        out.push({ column: item.column, name: item.column.replace('_', ' '), value: item.value, share: c.share, values: 1 });
      }
    }));
    return out;
  }, [options]);

  const pickCandidate = (opts: NewNormalOptions, index: number, win?: string) => {
    const c = opts.candidates[index];
    setTicked(c.scope.map((s) => s.column)); setWindow(win ?? c.window); setCustom(false);
  };

  // The options come back at once (no model call). The engine's own recommendation arrives afterwards and replaces
  // the rule-based one, unless the analyst has already chosen.
  useEffect(() => {
    let cancelled = false;
    touched.current = false;
    api.newNormal(sessionId, true).then((o) => {
      if (cancelled) return;
      setOptions(o);
      if (o.advice.choice >= 0) pickCandidate(o, o.advice.choice, o.advice.window);
      api.newNormal(sessionId).then((full) => {
        if (cancelled) return;
        setOptions((now) => (now ? { ...now, advice: full.advice, engine: full.engine } : full));
        if (!touched.current && full.advice.choice >= 0) pickCandidate(full, full.advice.choice, full.advice.window);
      }).catch(() => undefined);
    }).catch((e) => !cancelled && setError((e as Error).message));
    return () => { cancelled = true; };
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  // Work out what the ticked combination tolerates. Without the analyst's own numbers the server supplies the defaults
  // for it (and they replace what is shown); with them, only the sentence and the preview are refreshed.
  const scope = dimensions.filter((d) => ticked.includes(d.column)).map((d) => ({ column: d.column, value: d.value }));
  const key = `${scope.map((s) => `${s.column}=${s.value}`).join(',')}|${window}|${custom ? `${level}|${days}|${hours}` : ''}`;
  useEffect(() => {
    if (!active || scope.length === 0) { setResult(null); return; }
    const mine = ++latest.current;
    setPending(true);
    const timer = setTimeout(() => {
      const own = custom && Number(level) > 0
        ? { level: Number(level), weekdays: days.length ? days : null, hours } : null;
      api.newNormalEvaluate(sessionId, scope, window, own).then((r) => {
        if (mine !== latest.current) return;
        setResult(r); setPending(false);
        if (!custom) {
          setLevel(String(r.chosen.level)); setDays(r.chosen.weekdays ?? []);
          setHours(r.chosen.hours ? [r.chosen.hours[0], r.chosen.hours[1]] : null);
        }
      }).catch((e) => { if (mine === latest.current) { setError((e as Error).message); setPending(false); } });
    }, 250);
    return () => clearTimeout(timer);
  }, [active, key, sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!active || !result || pending || !(Number(level) > 0)) { onChange(null); return; }
    onChange({ scope, level: Number(level), weekdays: days.length ? days : null, hours, level_kind: result.level_kind,
      per: result.per });
  }, [active, result, pending, level, days, hours]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!options) return <p className="muted">Working out what this could be the new normal of…</p>;
  if (options.candidates.length === 0) return active ? <p className="muted">{options.advice.reason}</p> : null;
  const { advice } = options;
  const choose = (i: number) => { touched.current = true; onActivate(); pickCandidate(options, i); };
  const tick = (column: string, on: boolean) => {
    touched.current = true; onActivate(); setCustom(false);
    setTicked(on ? [...ticked, column] : ticked.filter((c) => c !== column));
  };
  const edit = (change: () => void) => { touched.current = true; setCustom(true); change(); };

  return (
    <fieldset className={`rule new-normal ${active ? 'active' : ''}`}>
      <legend>If this is the new normal: what of?</legend>
      <p className="muted small">Pick the narrowest thing that explains the activity. Each option says what it would
        tolerate and what would still alert. Choosing one ticks the boxes below, which you can change.</p>
      {advice.question && <p className="question" role="note">{advice.question}</p>}
      <div className="candidates" role="radiogroup" aria-label="What the new normal is about">
        {options.candidates.map((c, i) => {
          const on = active && sameSet(ticked, c.scope.map((s) => s.column)) && !custom;
          return (
            <label key={c.label} className={on ? 'chosen' : ''}>
              <input type="radio" name="scope" checked={on} onChange={() => choose(i)} />
              <span>
                <strong>{c.label}</strong>{' '}
                <span className="muted small">{(c.share * 100).toFixed(0)}% of the activity</span>
                {i === advice.choice && <span className="badge source">suggested</span>}
                <br /><span className="small">{c.why}</span>
                <br /><Tolerates tolerated={c.tolerated} stillAlerts={c.still_alerts} />
              </span>
            </label>
          );
        })}
      </div>
      {advice.reason && <p className="advice small"><strong>Why the suggestion:</strong> {advice.reason}</p>}
      <div className="dimensions" role="group" aria-label="What the new normal applies to">
        <p className="small"><strong>It applies to activity</strong> (untick any you do not want to restrict it by):</p>
        {dimensions.map((d) => (
          <label key={d.column} className="dimension">
            <input type="checkbox" checked={ticked.includes(d.column)} onChange={(e) => tick(d.column, e.target.checked)} />
            <span><strong>{d.name}</strong> {d.value} <span className="muted small">{(d.share * 100).toFixed(0)}% of it
              {d.values > 1 ? `, of ${d.values} seen` : ''}</span></span>
          </label>
        ))}
        {active && scope.length === 0 && <p className="error-text small">Tick at least one, or the rule would cover everything.</p>}
      </div>

      {active && result && scope.length > 0 && (
        <div className="recording" aria-live="polite">
          <p><strong>This would record:</strong></p>
          <Tolerates tolerated={result.tolerated} stillAlerts={result.still_alerts} />
          {!result.covers_incident && (
            <p className="small warn">This is only {(result.share * 100).toFixed(0)}% of the incident's activity, so a
              re-trawl would not treat the incident as covered by it.</p>
          )}
          <div className="form-row">
            <label>When
              <select value={window} onChange={(e) => { touched.current = true; setCustom(false); setWindow(e.target.value); }}>
                {Object.keys(result.windows).map((w) => (
                  <option key={w} value={w}>{WINDOW_NAMES[w]} ({(result.windows[w].covers * 100).toFixed(0)}% of this activity)</option>
                ))}
              </select>
            </label>
            <label>{result.level_kind === 'delay' ? 'Longest delay that is still normal (seconds)'
              : result.level_kind === 'floor' ? `Fewest events per ${result.per} that is still normal`
              : `Most ${result.unit} per day that are still normal`}
              <input type="number" min={1} value={level} onChange={(e) => edit(() => setLevel(e.target.value))} />
            </label>
          </div>
          <p className="muted small">{result.level_kind === 'delay'
            ? `Default level: the longest delay seen (${duration(result.observed_per_day)}) plus ${Math.round(options.margin * 100)}%.`
            : result.level_kind === 'floor'
            ? `Default level: the lowest volume seen (${result.observed_per_day.toLocaleString()}) less ${Math.round(options.margin * 100)}%.`
            : `Default level: the busiest day seen here (${result.observed_per_day} ${result.unit}) plus ${Math.round(options.margin * 100)}%.`}
            {' '}Applies on{' '}
            {DAYS.map((d, i) => (
              <label key={d} className="day"><input type="checkbox" checked={days.includes(i + 1)} onChange={(e) =>
                edit(() => setDays(e.target.checked ? [...days, i + 1].sort() : days.filter((x) => x !== i + 1)))} />{d}</label>
            ))}
            {hours && <> between {String(hours[0]).padStart(2, '0')}:00 and {String(hours[1]).padStart(2, '0')}:59</>}
          </p>
          {result.preview && (
            <p className="muted small">{result.preview.feed
              ? `Over the previous ${result.preview.days} days the feed was like this ${result.preview.events} time(s) inside this window, on ${result.preview.active_days} day(s)${result.preview.days_over_level > 0 ? `; ${result.preview.days_over_level} of them went beyond this level: consider changing it.` : '.'}`
              : `Over the previous ${result.preview.days} days this would have covered ${result.preview.events} events on ${result.preview.active_days} days; the busiest was ${result.preview.busiest_day}${result.preview.days_over_level > 0 ? `, and ${result.preview.days_over_level} day(s) were above this level: consider raising it.` : '.'}`}</p>
          )}
        </div>
      )}
      {active && pending && <p className="muted small">Working out what that would record…</p>}
    </fieldset>
  );
}

