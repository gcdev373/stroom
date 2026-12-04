// The kill chain, one stage at a time. Selecting a stage shows what was seen, why it matters, the pivots that check it
// (each with a one-line takeaway and a chart), and a few raw events. Stages with nothing to look at are not selectable.
import { useEffect, useState } from 'react';
import { api } from './api';
import { StageChart } from './StageChart';
import { when } from './format';
import type { Incident, StageSummary, StageView } from './types';

function Evidence({ stage }: { stage: StageView }) {
  return (
    <div className="stage-evidence">
      <p className="why">{stage.why}</p>
      {stage.saw && <p className="saw"><strong>What we saw:</strong> {stage.saw}</p>}
      {stage.checked && <p className="muted" role="note"><strong>Looked for: {stage.looked_for}.</strong> {stage.checked}</p>}
      {stage.chart && <StageChart chart={stage.chart} />}
      {/* The detail behind the chart: each check as a table, for the analyst who wants the numbers. */}
      <details open={!stage.chart}>
        <summary>The checks behind this ({stage.pivots.length})</summary>
        <div className="auto-grid">
          {stage.pivots.map((p) => (
            <article key={p.key} className="panel auto-pivot">
              <h4>{p.title}</h4>
              {p.error ? <p className="error-text">{p.error}</p> : <p className="takeaway">{p.takeaway}</p>}
              {!p.error && p.rows.length > 0 && (
                <div className="table-wrap"><table>
                  <thead><tr>{p.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                  <tbody>{p.rows.slice(0, 10).map((row, i) => (
                    <tr key={i}>{p.columns.map((c) => <td key={c}>{c === 'bucket' ? when(String(row[c])) : String(row[c] ?? '∅')}</td>)}</tr>
                  ))}</tbody>
                </table></div>
              )}
              <p className="muted small">{p.description}</p>
            </article>
          ))}
        </div>
      </details>
      {stage.events.length > 0 && (
        <details open={stage.events.length <= 8}>
          <summary>{stage.events.length} of the events behind this stage</summary>
          <div className="table-wrap"><table>
            <thead><tr><th>Time</th><th>System</th><th>Action</th><th>Type</th><th>Account</th><th>From</th><th>To</th><th>Detail</th></tr></thead>
            <tbody>{stage.events.map((e, i) => (
              <tr key={i}><td>{when(e.event_time)}</td><td>{e.system}</td><td>{e.action}</td><td>{e.type_id}</td><td>{e.user_id ?? ''}</td>
                <td>{e.src_host ?? e.src_ip ?? ''}</td><td>{e.dest_host ?? ''}{e.dest_port ? `:${e.dest_port}` : ''}</td>
                <td>{e.command ?? e.description ?? ''}</td></tr>
            ))}</tbody>
          </table></div>
        </details>
      )}
    </div>
  );
}

export function StagePanel({ incident, stages, onEntities }: {
  incident: Incident; stages: StageSummary[]; onEntities?: (names: string[]) => void;
}) {
  const first = stages.findIndex((s) => s.seen);
  const [index, setIndex] = useState(first < 0 ? 0 : first);
  const [view, setView] = useState<StageView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const current = stages[index];
  const selectable = stages.map((s, i) => (s.selectable ? i : -1)).filter((i) => i >= 0);
  const step = (dir: 1 | -1) => {
    const at = selectable.indexOf(index);
    const next = selectable[at + dir];
    if (next !== undefined) setIndex(next);
  };

  useEffect(() => {
    if (!current?.selectable) { setView(null); return; }
    setView(null); setError(null);
    api.stage(incident.incident_id, current.stage).then(setView).catch((e) => setError((e as Error).message));
  }, [incident.incident_id, current?.stage, current?.selectable]);

  useEffect(() => {
    if (view && onEntities) onEntities([view.stage]);
  }, [view, onEntities]);

  return (
    <section className="panel chain" aria-label="Attack chain" onKeyDown={(e) => {
      if (e.key === 'ArrowRight') step(1); if (e.key === 'ArrowLeft') step(-1);
    }}>
      <h3>The sequence <span className="muted small">select a stage to see its evidence</span></h3>
      <ol className="stages" role="tablist">
        {stages.map((s, i) => (
          <li key={s.stage} className={`${s.seen ? 'seen' : 'unseen'} ${i === index ? 'current' : ''}`}>
            <button role="tab" aria-selected={i === index} disabled={!s.selectable} onClick={() => setIndex(i)}>
              <strong>{s.stage}</strong>
              <span>{s.seen ? s.what : s.selectable ? 'not flagged: checked directly' : 'not seen'}</span>
              {s.time && <span className="muted small">{when(s.time)}</span>}
            </button>
          </li>
        ))}
      </ol>
      {incident.chain?.alert && incident.chain.alert.late_minutes >= 5 && (
        <p className="muted small">The alert reached the log {incident.chain.alert.late_minutes} minutes after it happened: the
          data source was running late, so a quiet period here should not be read as nothing happening.</p>
      )}
      {error && <p className="error-text" role="alert">{error}</p>}
      {!view && !error && current?.selectable && <p className="muted">Loading the evidence…</p>}
      {view && <Evidence stage={view} />}
      <p className="stage-nav">
        <button className="secondary" onClick={() => step(-1)} disabled={selectable.indexOf(index) <= 0}>← Previous stage</button>{' '}
        <button className="secondary" onClick={() => step(1)} disabled={selectable.indexOf(index) >= selectable.length - 1}>Next stage →</button>
      </p>
    </section>
  );
}
