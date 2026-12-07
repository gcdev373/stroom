// The view of the one set of tick boxes: what the benign decision applies to, with shortcuts to the sensible
// combinations and the level, days and hours it would record. The sentences for each outcome live in Outcomes.tsx.
import { duration } from './format';
import type { ScopeState } from './useScope';

export const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const WINDOW_NAMES: Record<string, string> = {
  working_hours: 'Working hours', observed: 'The hours it was seen', all: 'At any time',
};

/** The two sentences every outcome carries: what would be tolerated and what would still alert. */
export function Tolerates({ tolerated, stillAlerts }: { tolerated: string; stillAlerts: string }) {
  return (
    <span className="tolerates small">
      <strong>Tolerated:</strong> {tolerated}.
      <br /><strong>Still alerts:</strong> {stillAlerts}.
    </span>
  );
}

const sameSet = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));

export function ScopeBoxes({ s }: { s: ScopeState }) {
  const { options, dimensions } = s;
  if (!options || dimensions.length === 0) return null;
  const { advice } = options;
  return (
    <fieldset className="rule scope">
      <legend>What does this apply to?</legend>
      <p className="muted small">Tick what the activity was by, from and against. The wording of every benign outcome
        below follows your ticks. Narrower is safer: it leaves everything you do not tick still watched.</p>
      {advice.question && <p className="question" role="note">{advice.question}</p>}
      <div className="dimensions" role="group" aria-label="What the decision applies to">
        {dimensions.map((d) => (
          <label key={d.column} className="dimension">
            <input type="checkbox" checked={s.ticked.includes(d.column)} onChange={(e) => s.tick(d.column, e.target.checked)} />
            <span><strong>{d.name}</strong> {d.value} <span className="muted small">{(d.share * 100).toFixed(0)}% of the
              activity{d.values > 1 ? `, of ${d.values} seen` : ''}</span></span>
          </label>
        ))}
      </div>
      {options.candidates.length > 0 && (
        <p className="small presets">Shortcuts:{' '}
          {options.candidates.map((c, i) => (
            <button key={c.label} type="button" className={`link ${sameSet(s.ticked, c.scope.map((x) => x.column)) ? 'on' : ''}`}
              onClick={() => s.preset(i)} title={c.why}>
              {c.label}{i === advice.choice ? ' (suggested)' : ''}
            </button>
          ))}
        </p>
      )}
      {advice.reason && <p className="advice small"><strong>Why the suggestion:</strong> {advice.reason}</p>}
      {s.scope.length === 0 && <p className="error-text small">Tick at least one, or the decision would cover everything.</p>}
    </fieldset>
  );
}

/** The level, window and days a rule would record, with a note on what the default is and a preview. */
export function LevelEditor({ s }: { s: ScopeState & { decision?: string } }) {
  const { result, options } = s;
  if (!result || !options) return null;
  const margin = Math.round(options.margin * 100);
  const pv = result.preview;
  return (
    <div className="recording">
      <h4>{s.decision === '' ? 'If you record a benign outcome, it applies' : 'It applies'}</h4>
      {!result.covers_incident && (
        <p className="small warn">This is only {(result.share * 100).toFixed(0)}% of the incident's activity, so a re-trawl
          would not treat the incident as covered by it.</p>
      )}
      <div className="form-row">
        <label>When
          <select value={s.window} onChange={(e) => s.setWindow(e.target.value)}>
            {Object.keys(result.windows).map((w) => (
              <option key={w} value={w}>{WINDOW_NAMES[w]} ({(result.windows[w].covers * 100).toFixed(0)}% of this activity)</option>
            ))}
          </select>
        </label>
        <label>{result.level_kind === 'delay' ? 'Longest delay that is still normal (seconds)'
          : result.level_kind === 'floor' ? `Fewest events per ${result.per} that is still normal`
          : `Most ${result.unit} per day that are still normal`}
          <input type="number" min={1} value={s.level} onChange={(e) => s.edit(() => s.setLevel(e.target.value))} />
        </label>
      </div>
      <p className="muted small">{result.level_kind === 'delay'
        ? `Default level: the longest delay seen (${duration(result.observed_per_day)}) plus ${margin}%.`
        : result.level_kind === 'floor'
        ? `Default level: the lowest volume seen (${result.observed_per_day.toLocaleString()}) less ${margin}%.`
        : `Default level: the busiest day seen here (${result.observed_per_day} ${result.unit}) plus ${margin}%.`}
      </p>
      <div className="when-days">
        <strong>Days:</strong>{' '}
        {DAYS.map((d, i) => (
          <label key={d} className="day"><input type="checkbox" checked={s.days.includes(i + 1)} onChange={(e) =>
            s.edit(() => s.setDays(e.target.checked ? [...s.days, i + 1].sort() : s.days.filter((x) => x !== i + 1)))} />{d}</label>
        ))}
        <button type="button" className="link" onClick={() => s.edit(() => s.setDays([1, 2, 3, 4, 5]))}>working days</button>{' '}
        <button type="button" className="link" onClick={() => s.edit(() => s.setDays([]))}>every day</button>
        <span className="muted small"> (none ticked means every day)</span>
      </div>
      <div className="when-hours">
        <strong>Hours:</strong>{' '}
        <label className="day"><input type="checkbox" checked={!s.hours} onChange={(e) =>
          s.edit(() => s.setHours(e.target.checked ? null : [8, 17]))} />any hour</label>
        {s.hours && (
          <>
            from <input type="number" min={0} max={23} aria-label="From hour" value={s.hours[0]}
              onChange={(e) => s.edit(() => s.setHours([Math.min(23, Math.max(0, Number(e.target.value))), s.hours![1]]))} />:00
            to <input type="number" min={0} max={23} aria-label="To hour" value={s.hours[1]}
              onChange={(e) => s.edit(() => s.setHours([s.hours![0], Math.min(23, Math.max(0, Number(e.target.value)))]))} />:59{' '}
            <button type="button" className="link" onClick={() => s.edit(() => s.setHours(options.working_hours.hours as [number, number]))}>
              working hours</button>
          </>
        )}
      </div>
      {pv && (
        <p className="muted small">{pv.feed
          ? `Over the previous ${pv.days} days the feed was like this ${pv.events} time(s) inside this window, on ${pv.active_days} day(s)${pv.days_over_level > 0 ? `; ${pv.days_over_level} of them went beyond this level: consider changing it.` : '.'}`
          : `Over the previous ${pv.days} days this would have covered ${pv.events} events on ${pv.active_days} days; the busiest was ${pv.busiest_day}${pv.days_over_level > 0 ? `, and ${pv.days_over_level} day(s) were above this level: consider raising it.` : '.'}`}</p>
      )}
    </div>
  );
}
