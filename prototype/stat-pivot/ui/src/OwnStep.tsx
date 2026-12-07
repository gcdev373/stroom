// Analyst-built step ("pivot on anything") and a free-text question to the AI.
// The step builder produces the same pivot spec the AI produces, so both are validated and run identically.
import { useState } from 'react';
import type { Exchange, Finding, Ontology, PivotSpec } from './types';

export function OwnStep({ ontology, finding, busy, asking, conversation, onRun, onAsk }: {
  ontology: Ontology | null;
  finding: Finding;
  busy: boolean;
  /** The question being answered right now (the model can take a while), shown at once so the page is never silent. */
  asking: string | null;
  conversation: Exchange[];
  onRun: (spec: PivotSpec) => void;
  onAsk: (question: string) => void;
}) {
  const dims = ontology ? Object.keys(ontology.dimensions).sort() : [];
  const [groupBy, setGroupBy] = useState('user');
  const [measure, setMeasure] = useState('count');
  const [grain, setGrain] = useState<'none' | 'hour' | 'day'>('none');
  const [scoped, setScoped] = useState(true);
  const [fromHours, setFromHours] = useState(-24);
  const [toHours, setToHours] = useState(24);
  const [question, setQuestion] = useState('');

  const build = (): PivotSpec => ({
    title: `By ${groupBy}${scoped ? ` for ${finding.entity}` : ''}`,
    rationale: 'Analyst-defined step',
    intent: 'custom',
    filters: scoped ? [{ dim: finding.entity_dim, op: 'eq', values: [finding.entity] }] : [],
    window: { anchor: 'finding', from_hours: fromHours, to_hours: toHours, start: null, end: null },
    measure,
    group_by: groupBy ? [groupBy] : [],
    time_grain: grain,
    compare: 'none',
    view: grain === 'none' ? 'bar' : 'timeline',
    limit: 25,
  });

  return (
    <section className="panel own">
      <h3>Your own step</h3>
      <div className="form-row">
        <label>Break down by
          <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
            <option value="">(nothing)</option>
            {dims.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </label>
        <label>Measure
          <select value={measure} onChange={(e) => setMeasure(e.target.value)}>
            <option value="count">events</option>
            <option value="distinct:user">distinct users</option>
            <option value="distinct:device">distinct devices</option>
            <option value="distinct:object">distinct objects</option>
            <option value="delay">receipt delay</option>
          </select>
        </label>
        <label>Over time
          <select value={grain} onChange={(e) => setGrain(e.target.value as 'none' | 'hour' | 'day')}>
            <option value="none">no</option><option value="hour">per hour</option><option value="day">per day</option>
          </select>
        </label>
        <label><input type="checkbox" checked={scoped} onChange={(e) => setScoped(e.target.checked)} />
          only {finding.entity}</label>
        <label>From (h)<input type="number" value={fromHours} onChange={(e) => setFromHours(Number(e.target.value))} /></label>
        <label>To (h)<input type="number" value={toHours} onChange={(e) => setToHours(Number(e.target.value))} /></label>
        <button onClick={() => onRun(build())} disabled={busy}>Run</button>
      </div>
      <form className="form-row ask" onSubmit={(e) => { e.preventDefault(); if (question.trim()) { onAsk(question.trim()); setQuestion(''); } }}>
        <input aria-label="Ask the assistant" placeholder="Ask the assistant, e.g. are the new users all in one department?"
          value={question} maxLength={1000} onChange={(e) => setQuestion(e.target.value)} />
        <button type="submit" disabled={busy || !question.trim()}>{asking ? 'Asking…' : 'Ask'}</button>
      </form>
      <ol className="conversation" aria-live="polite">
        {conversation.map((x, i) => (
          <li key={`${x.at}-${i}`}>
            <p className="q"><strong>You asked:</strong> {x.question}</p>
            <p className={`a ${x.error ? 'error-text' : ''}`}>
              {x.answer ?? 'The assistant gave no direct answer. See the updated assessment above.'}</p>
          </li>
        ))}
        {asking && (
          <li className="pending">
            <p className="q"><strong>You asked:</strong> {asking}</p>
            <p className="a muted">The assistant is working on it: it can look things up as well as read what has been
              found, so this can take a minute…</p>
          </li>
        )}
      </ol>
    </section>
  );
}
