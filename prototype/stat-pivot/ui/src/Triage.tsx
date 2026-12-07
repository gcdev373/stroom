// Triage a finding: ghosted-baseline chart, AI assessment with step cards, the evidence trail, own steps, decision.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AssessmentPanel } from './Assessment';
import { BaselineChart } from './charts';
import { DecisionPanel } from './Decision';
import { findingSummary, findingTitle, measureLabel, when } from './format';
import { OwnStep } from './OwnStep';
import { go } from './router';
import { StepView, TrailList } from './Trail';
import type { Ontology, PivotSpec, StepEntry } from './types';
import { useSession } from './useSession';

export function Triage({ findingId, step, ontology, incidentId, onStep, initialSpec }: {
  findingId: string; step: number | null; ontology: Ontology | null;
  /** When triaging from an incident: opens the session through it, and navigates within the incident. */
  incidentId?: string; onStep?: (index: number | null) => void;
  /** A step to run as soon as the session is open (the suggested-step tile the analyst clicked). */
  initialSpec?: PivotSpec | null;
}) {
  const { view, busy, error, runStep, ask, asking } = useSession(findingId, incidentId);
  const [notice, setNotice] = useState<string | null>(null);
  const opened = useRef(Date.now());
  const initialDone = useRef(false);

  const steps = useMemo(() => (view?.trail ?? []).filter((e): e is StepEntry => e.type === 'step'), [view]);
  const stepIndex = useMemo(() => Object.fromEntries(steps.map((s, i) => [s.step_id, i])), [steps]);
  const focus = useCallback((i: number) => {
    const index = i < 0 ? null : i;
    if (onStep) onStep(index);
    else go({ name: 'finding', findingId, step: index });
  }, [findingId, onStep]);
  const run = async (spec: PivotSpec, proposed: boolean) => {
    const index = await runStep(spec, proposed);
    if (index !== undefined && index >= 0) focus(index);
  };

  // Run the clicked suggestion once, when the session is ready. If it matches a step the trail already holds (an
  // automatic pivot), show that one instead of running it a second time.
  useEffect(() => {
    if (!view || !initialSpec || initialDone.current) return;
    initialDone.current = true;
    const existing = steps.findIndex((s) => s.spec.title === initialSpec.title);
    if (existing >= 0) focus(existing);
    else void run(initialSpec, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, initialSpec]);

  if (error && !view) return <p className="error-text" role="alert">{error}</p>;
  if (!view) return <p className="muted">Opening the finding and asking the assistant for a first assessment…</p>;

  const f = view.finding;
  const focusedStep = step !== null ? steps[step] : undefined;
  return (
    <div className="triage">
      <header className="finding-head">
        <a href="#/" className="link">← Findings</a>
        <h1>{findingTitle(f)}</h1>
        <p className="muted">{f.kind} · {findingSummary(f)} · score {f.score}
          {f.source_health === 'degraded' && <span className="badge degraded" title={f.degraded_feeds ?? ''}>source degraded</span>}
          {f.status === 'rule_exceeded' && <span className="badge exceeded">exceeds a known-behaviour rule</span>}
        </p>
      </header>
      <div className="triage-grid">
        <aside>
          <TrailList trail={view.trail} focused={step} onFocus={focus} />
          {view.context.source_health.length > 0 && (
            <div className="panel health-note">
              <h3>Source health</h3>
              {view.context.source_health.map((h, i) => (
                <p key={i}><span className={`badge ${h.status}`}>{h.feed} {h.status}</span> {when(h.start)} – {when(h.end)}</p>
              ))}
            </div>
          )}
          {view.context.recorded_knowledge.rules.length > 0 && (
            <div className="panel">
              <h3>Recorded knowledge</h3>
              {view.context.recorded_knowledge.rules.map((r) => <p key={r.rule_id} className="small">{r.kind} {r.rule_id}</p>)}
            </div>
          )}
        </aside>
        <main>
          {notice && <p className="notice" role="status">{notice} <a href="#/rules">View rules</a></p>}
          {error && <p className="error-text" role="alert">{error}</p>}
          {focusedStep
            ? <StepView step={focusedStep} index={step ?? 0} />
            : (
              <section className="panel">
                <h2>{measureLabel(view.series.measure)}{view.series.action !== '*' ? ` · ${view.series.action}` : ''} for {f.entity}</h2>
                <BaselineChart points={view.series.points} highlight={view.series.highlight} label={measureLabel(view.series.measure)} />
              </section>
            )}
          {view.assessment && (
            <AssessmentPanel assessment={view.assessment} engine={view.engine} busy={busy}
              onRun={(s) => run(s.spec, true)} onRefresh={() => ask(null)}
              onFocusStep={(id) => stepIndex[id] !== undefined && focus(stepIndex[id])} stepIndex={stepIndex} />
          )}
          <OwnStep ontology={ontology} finding={f} busy={busy} asking={asking} conversation={view.conversation ?? []} onRun={(s) => run(s, false)} onAsk={(q) => ask(q)} />
          <DecisionPanel sessionId={view.session_id} finding={f} options={view.decision_options}
            onDecided={(msg) => {
              const seconds = Math.round((Date.now() - opened.current) / 1000);
              setNotice(`${msg} Time to decision: ${seconds}s.`);
              recordTiming(f.finding_id, seconds, steps.length);
            }} />
        </main>
      </div>
    </div>
  );
}

// Interaction timing for the "shortens the time to understand an outlier" measure. Kept in this browser only.
function recordTiming(findingId: string, seconds: number, stepsRun: number) {
  const key = 'statpivot.timings';
  const all = JSON.parse(localStorage.getItem(key) ?? '[]') as unknown[];
  all.push({ findingId, seconds, stepsRun, at: new Date().toISOString() });
  localStorage.setItem(key, JSON.stringify(all.slice(-500)));
}
