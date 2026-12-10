// The incident page. Everything above the assessment is on screen immediately (headline, who is involved, the
// ghosted chart and the automatic pivots). The assessment arrives afterwards; until then a progress line shows.
import { useEffect, useState } from 'react';
import { api } from './api';
import { AssessmentPanel } from './Assessment';
import { BaselineChart } from './charts';
import { findingTitle, measureLabel } from './format';
import { GapPanel } from './GapPanel';
import { GraphTile } from './GraphTile';
import { AutoPivotCard, EventHealthPanel, Story } from './IncidentParts';
import { StagePanel } from './StagePanel';
import { go, replace } from './router';
import { EarlierActivity } from './EarlierActivity';
import { GroupNote } from './GroupNote';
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

/** A finding opened from the "All findings" list. It is shown as the page for its incident, focused on it, so it
 * gets the same instant page and background assessment as every other way in. The lookup is a single quick query. */
export function FindingPage({ findingId, step, ontology }: { findingId: string; step: number | null; ontology: Ontology | null }) {
  const [incidentId, setIncidentId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    setIncidentId(null);
    setError(null);
    api.incidentOfFinding(findingId).then(({ incident_id }) => {
      if (cancelled) return;
      // Replace this URL so that Back returns to the list, not to a redirect that bounces forward again.
      replace({ name: 'incident', incidentId: incident_id, step, focus: findingId });
      setIncidentId(incident_id);
    }).catch((e) => !cancelled && setError((e as Error).message));
    return () => { cancelled = true; };
  }, [findingId, step]);
  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!incidentId) return <p className="muted">Loading…</p>;
  return <IncidentPage incidentId={incidentId} step={step} focus={findingId} ontology={ontology} />;
}

export function IncidentPage({ incidentId, step, focus = null, ontology }: {
  incidentId: string; step: number | null; focus?: string | null; ontology: Ontology | null;
}) {
  const { view, assessment, error, restart, reload } = useIncident(incidentId, focus);
  const [investigating, setInvestigating] = useState(false);
  // The suggested step the analyst clicked; the investigation runs it once its session is open.
  const [queued, setQueued] = useState<PivotSpec | null>(null);
  if (error && !view) return <p className="error-text" role="alert">{error}</p>;
  if (!view) return <p className="muted">Loading…</p>;
  const { incident } = view;
  if (investigating || step !== null) {
    return (
      <div>
        <button className="link" onClick={() => { setInvestigating(false); setQueued(null); go({ name: 'incident', incidentId, step: null, focus }); }}>
          ← Back to the incident</button>
        <Triage findingId={view.focus_finding_id} step={step} ontology={ontology} initialSpec={queued}
          incidentId={incidentId} onStep={(i) => go({ name: 'incident', incidentId, step: i, focus })} />
      </div>
    );
  }
  // Automatic pivots are in the session's trail in this order, so a cited pivot key maps to a step number.
  const autoIds = Object.fromEntries(view.auto_pivots.filter((p) => !p.error).map((p, i) => [p.key, i]));
  const investigate = (spec: PivotSpec | null) => { setQueued(spec); setInvestigating(true); };
  return (
    <div className="incident-page">
      <a href={`#/category/${incident.category}`} className="link">← {incident.category.replace('_', ' ')}</a>
      <Story incident={incident} centres={view.centres} closed={view.closed_finding_ids.length} />
      {incident.group && <GroupNote group={incident.group} onChanged={reload} />}
      <EarlierActivity incidentId={incident.incident_id} groups={view.background ?? []} onChanged={reload} />
      {view.stages && <StagePanel incident={incident} stages={view.stages} />}
      <EventHealthPanel incident={incident} />
      <GapPanel incident={incident} gaps={view.gaps} />
      <div className="incident-grid">
        <GraphTile incidentId={incident.incident_id} />
        <section className="panel">
          <h3>{findingTitle(view.findings.find((f) => f.finding_id === view.focus_finding_id) ?? view.findings[0])}</h3>
          <BaselineChart points={view.series.points} highlight={view.series.highlight} label={measureLabel(view.series.measure)} />
        </section>
      </div>
      <h2 className="section-title">What we already checked</h2>
      <div className="auto-grid">
        {view.auto_pivots.map((p) => (
          <AutoPivotCard key={p.key} pivot={p} onOpen={() => {
            // Open this pivot's own step (they are the first steps in the session's trail, in this order).
            if (autoIds[p.key] !== undefined) go({ name: 'incident', incidentId, step: autoIds[p.key], focus });
            else investigate(null);
          }} />
        ))}
      </div>
      <AssessmentArea status={assessment} engine={view.engine} onRetry={restart} autoIds={autoIds}
        onRunStep={(s) => investigate(s.spec)}
        onOpenEvidence={(id) => { if (autoIds[id] !== undefined) go({ name: 'incident', incidentId, step: autoIds[id], focus }); }} />
      <p><button onClick={() => investigate(null)}>Investigate further and record a decision</button></p>
      {(incident.core_finding_ids ?? incident.finding_ids).length > 1 && (
        <details className="panel"><summary>{(incident.core_finding_ids ?? incident.finding_ids).length} findings in this incident</summary>
          <ul>{view.findings.filter((f) => (incident.core_finding_ids ?? incident.finding_ids).includes(f.finding_id)).map((f) => (
            <li key={f.finding_id}>
              <a href={`#/incident/${incidentId}/finding/${f.finding_id}`}
                className={f.finding_id === view.focus_finding_id ? 'current' : ''}>{findingTitle(f)}</a>{' '}
              <span className="muted small">{f.kind}</span>
            </li>
          ))}</ul>
        </details>
      )}
    </div>
  );
}
