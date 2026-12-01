// The evidence trail: every step run (by the AI's suggestion or the analyst), questions and the decision.
// Selecting a step shows its chart and table; selection is in the URL so back/forward walk the trail.
import { BaselineChart, StepChart } from './charts';
import { when } from './format';
import type { Row, StepEntry, TrailEntry } from './types';

export function TrailList({ trail, focused, onFocus }: {
  trail: TrailEntry[]; focused: number | null; onFocus: (index: number) => void;
}) {
  const steps = trail.filter((e): e is StepEntry => e.type === 'step');
  return (
    <nav className="trail" aria-label="Evidence trail">
      <h3>Evidence trail</h3>
      <ol>
        <li className={focused === null ? 'active' : ''}>
          <a href="#" onClick={(e) => { e.preventDefault(); onFocus(-1); }}>The finding</a>
        </li>
        {steps.map((step, i) => (
          <li key={step.step_id} className={focused === i ? 'active' : ''}>
            <a href="#" onClick={(e) => { e.preventDefault(); onFocus(i); }}>
              {i + 1}. {step.spec.title}
            </a>
            <span className="muted"> {step.proposed_by === 'ai' ? 'suggested' : 'own'} · {step.row_count} rows</span>
          </li>
        ))}
      </ol>
      {trail.filter((e) => e.type === 'question' || e.type === 'decision').map((e, i) => (
        <p key={i} className="muted small">
          {e.type === 'question' ? `Q: ${e.text}` : e.type === 'decision' ? `Decision: ${e.decision}` : ''}
        </p>
      ))}
    </nav>
  );
}

export function StepView({ step, index }: { step: StepEntry; index: number }) {
  return (
    <section className="panel step">
      <header className="panel-head">
        <h2>Step {index + 1}: {step.spec.title}</h2>
        <span className="muted small">{step.prefetched ? 'ready in advance' : `${step.ms} ms`} · {when(step.at)}</span>
      </header>
      <p className="description" title="Exactly what was run">{step.description}</p>
      {step.spec.rationale && <p className="muted">{step.spec.rationale}</p>}
      {step.overlay && step.overlay.length > 0
        ? <BaselineChart points={step.overlay} label={step.spec.measure} height={220} />
        : <StepChart columns={step.columns} rows={step.rows} view={step.spec.view} />}
      <ResultTable columns={step.columns} rows={step.rows} />
      {step.row_count === 0 && <p className="muted">No matching events. Absence is evidence too.</p>}
    </section>
  );
}

function ResultTable({ columns, rows }: { columns: string[]; rows: Row[] }) {
  if (!rows.length) return null;
  const shown = rows.slice(0, 50);
  return (
    <div className="table-wrap">
      <table>
        <thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>
          {shown.map((row, i) => (
            <tr key={i}>{columns.map((c) => <td key={c}>{c === 'bucket' ? when(String(row[c])) : String(row[c] ?? '∅')}</td>)}</tr>
          ))}
        </tbody>
      </table>
      {rows.length > shown.length && <p className="muted small">Showing {shown.length} of {rows.length} rows.</p>}
    </div>
  );
}
