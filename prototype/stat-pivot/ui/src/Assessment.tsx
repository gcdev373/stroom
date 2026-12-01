// The AI's assessment: what happened, significance, hypotheses (with their evidence) and proposed next steps.
import type { Assessment, ProposedStep } from './types';

const STATUS_LABEL = { open: 'open', supported: 'supported', ruled_out: 'ruled out' } as const;

export function AssessmentPanel({ assessment, engine, busy, onRun, onRefresh, onFocusStep, stepIndex }: {
  assessment: Assessment;
  engine: string;
  busy: boolean;
  onRun: (step: ProposedStep) => void;
  onRefresh: () => void;
  onFocusStep: (stepId: string) => void;
  stepIndex: Record<string, number>;
}) {
  return (
    <section className={`panel assessment ${assessment.error ? 'error' : ''}`} aria-live="polite">
      <header className="panel-head">
        <h2>Assessment</h2>
        <span className={`engine ${engine}`} title={engine === 'mock'
          ? 'No LLM endpoint configured: a deterministic rule-based stand-in is producing these suggestions'
          : 'Produced by the configured model'}>{engine === 'mock' ? 'mock AI' : 'AI'}</span>
        <span className={`significance ${assessment.significance}`}>{assessment.significance} significance</span>
        <button className="link" onClick={onRefresh} disabled={busy}>Update from evidence</button>
      </header>
      <p className="headline">{assessment.headline}</p>
      <p>{assessment.what_happened}</p>
      {assessment.caveats.length > 0 && (
        <ul className="caveats">{assessment.caveats.map((c, i) => <li key={i}>⚠ {c}</li>)}</ul>
      )}
      {assessment.hypotheses.length > 0 && (
        <>
          <h3>Possible explanations</h3>
          <ul className="hypotheses">
            {assessment.hypotheses.map((h) => (
              <li key={h.id} className={`hyp ${h.status} ${h.kind}`}>
                <span className="hyp-status">{STATUS_LABEL[h.status]}</span>
                <span className="hyp-kind">{h.kind.replace('_', ' ')}</span>
                <span>{h.statement}</span>
                {h.evidence.map((ev) => (
                  <button key={ev} className="evidence" onClick={() => onFocusStep(ev)}
                    title="Show the step this is based on">
                    {stepIndex[ev] !== undefined ? `step ${stepIndex[ev] + 1}` : ev}
                  </button>
                ))}
              </li>
            ))}
          </ul>
        </>
      )}
      <h3>Suggested next steps</h3>
      {assessment.steps.length === 0 && <p className="muted">No further steps suggested.</p>}
      <div className="cards">
        {assessment.steps.map((step, i) => (
          <button key={i} className="card" onClick={() => onRun(step)} disabled={busy}>
            <strong>{step.spec.title}</strong>
            <span className="rationale">{step.spec.rationale}</span>
            {step.tests.length > 0 && <span className="tests">tests {step.tests.join(', ')}</span>}
          </button>
        ))}
      </div>
    </section>
  );
}
