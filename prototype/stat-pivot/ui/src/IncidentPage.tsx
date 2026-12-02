// The incident page. Everything above the assessment is on screen immediately (headline, who is involved, the
// ghosted chart and the automatic pivots). The assessment arrives afterwards; until then a progress line shows.
import { useState } from 'react';
import { AssessmentPanel } from './Assessment';
import { BaselineChart } from './charts';
import { findingTitle, measureLabel } from './format';
import { AutoPivotCard, ChainTimeline, Story, WhoIsInvolved } from './IncidentParts';
import { go } from './router';
import { Triage } from './Triage';
import type { AssessmentStatus, Ontology, PivotSpec, ProposedStep } from './types';
import { useIncident } from './useIncident';

function AssessmentArea({ status, engine, autoIds, onRetry, onRunStep, onOpenEvidence }: {
  status: AssessmentStatus; engine: string; onRetry: () => void;
  /** Automatic pivots by key, so a hypothesis that cites "precedents" can show that card. */
  autoIds: Record<string, number>;
  /** The analyst clicked a suggested next step: open the investigation and run it. */
  onRunStep: (step: ProposedStep) => void;
  /** The analyst clicked the evidence a hypothesis cites. */
  onOpenEvidence: (id: string) => void;
}) {
  if (status.status === 'done' && status.assessment) {
    return (
      <AssessmentPanel assessment={status.assessment} engine={engine} busy={false} onRun={onRunStep}
        onRefresh={onRetry} onFocusStep={onOpenEvidence} stepIndex={autoIds} />
    );
  }
  if (status.status === 'error') {
    return (
      <section className="panel assessment error" role="alert">
        <h2>Assessment unavailable</h2>
        <p>{status.error}</p>
        <p className="muted">The statistics and automatic pivots above are unaffected. You can still investigate and
          record a decision.</p>
        <button onClick={onRetry}>Try again</button>
      </section>
    );
  }
  return (
    <section className="panel assessment pending" aria-live="polite">
      <h2>Assessment</h2>
      <p className="progress"><span className="spinner" aria-hidden="true" /> The assistant is reading the evidence above…
        {status.seconds !== undefined && ` ${Math.round(status.seconds)}s`}</p>
      <p className="muted small">Everything above is already complete; the assessment adds explanations and suggested next steps.</p>
    </section>
  );
}

export function IncidentPage({ incidentId, step, ontology }: { incidentId: string; step: number | null; ontology: Ontology | null }) {
  const { view, assessment, error, restart } = useIncident(incidentId);
  const [investigating, setInvestigating] = useState(false);
  // The suggested step the analyst clicked; the investigation runs it once its session is open.
  const [queued, setQueued] = useState<PivotSpec | null>(null);
  if (error && !view) return <p className="error-text" role="alert">{error}</p>;
  if (!view) return <p className="muted">Loading…</p>;
  const { incident } = view;
  if (investigating || step !== null) {
    return (
      <div>
        <button className="link" onClick={() => { setInvestigating(false); setQueued(null); go({ name: 'incident', incidentId, step: null }); }}>
          ← Back to the incident</button>
        <Triage findingId={incident.primary_finding_id} step={step} ontology={ontology} initialSpec={queued}
          incidentId={incidentId} onStep={(i) => go({ name: 'incident', incidentId, step: i })} />
      </div>
    );
  }
  // Automatic pivots are in the session's trail in this order, so a cited pivot key maps to a step number.
  const autoIds = Object.fromEntries(view.auto_pivots.filter((p) => !p.error).map((p, i) => [p.key, i]));
  const investigate = (spec: PivotSpec | null) => { setQueued(spec); setInvestigating(true); };
  return (
    <div className="incident-page">
      <a href={`#/category/${incident.category}`} className="link">← {incident.category.replace('_', ' ')}</a>
      <Story incident={incident} />
      <ChainTimeline incident={incident} />
      <div className="incident-grid">
        <WhoIsInvolved incident={incident} />
        <section className="panel">
          <h3>{findingTitle(view.findings.find((f) => f.finding_id === incident.primary_finding_id) ?? view.findings[0])}</h3>
          <BaselineChart points={view.series.points} highlight={view.series.highlight} label={measureLabel(view.series.measure)} />
        </section>
      </div>
      <h2 className="section-title">What we already checked</h2>
      <div className="auto-grid">
        {view.auto_pivots.map((p) => (
          <AutoPivotCard key={p.key} pivot={p} onOpen={() => {
            // Open this pivot's own step (they are the first steps in the session's trail, in this order).
            if (autoIds[p.key] !== undefined) go({ name: 'incident', incidentId, step: autoIds[p.key] });
            else investigate(null);
          }} />
        ))}
      </div>
      <AssessmentArea status={assessment} engine={view.engine} onRetry={restart} autoIds={autoIds}
        onRunStep={(s) => investigate(s.spec)}
        onOpenEvidence={(id) => { if (autoIds[id] !== undefined) go({ name: 'incident', incidentId, step: autoIds[id] }); }} />
      <p><button onClick={() => investigate(null)}>Investigate further and record a decision</button></p>
      {view.findings.length > 1 && (
        <details className="panel"><summary>{view.findings.length} findings in this incident</summary>
          <ul>{view.findings.map((f) => <li key={f.finding_id}><a href={`#/finding/${f.finding_id}`}>{findingTitle(f)}</a> <span className="muted small">{f.kind}</span></li>)}</ul>
        </details>
      )}
    </div>
  );
}
