// Dealing with several findings together: the findings chosen on an entity page, one decision over all of them, and a
// plain statement of what that leaves open. The decision panel is the same one used for a single finding; the server
// works the candidates and level out from the combined activity of the findings chosen.
import { useEffect, useState } from 'react';
import { api } from './api';
import { DecisionPanel } from './Decision';
import { findingSummary, findingTitle } from './format';
import type { Finding, SessionView } from './types';

const asFinding = (f: unknown) => f as Finding;
const KEY = (node: string) => `statpivot.together.${node}`;

/** Remember what was ticked for an entity, so the selection page (and a reload of it) can find it. */
export function rememberSelection(node: string, ids: string[]): void {
  sessionStorage.setItem(KEY(node), JSON.stringify(ids));
}

export function selectionOf(node: string): string[] {
  try {
    const found = JSON.parse(sessionStorage.getItem(KEY(node)) ?? '[]');
    return Array.isArray(found) ? found.map(String) : [];
  } catch {
    return [];
  }
}

export function SelectionPage({ ids, back }: { ids: string[]; back: string }) {
  const [view, setView] = useState<SessionView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const key = ids.join(',');
  useEffect(() => {
    setView(null); setError(null);
    if (ids.length === 0) return;
    api.openSelection(ids).then(setView).catch((e) => setError((e as Error).message));
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error) {
    return <section><a href={back} className="link">← Back</a><p className="error-text" role="alert">{error}</p></section>;
  }
  if (ids.length === 0) {
    return <section><a href={back} className="link">← Back</a><p className="muted">Nothing is ticked. Go back and tick the findings to deal with together.</p></section>;
  }
  if (!view || !view.selection) return <p className="muted">Opening the selection…</p>;
  const { selection } = view;
  const left = selection.leaves_open;
  return (
    <section className="selection-page">
      <a href={back} className="link">← Back</a>
      <h1>Deal with {selection.findings.length} finding{selection.findings.length === 1 ? '' : 's'} together</h1>
      <p className="muted">One decision, one reason, and it closes exactly these. Anything you did not tick stays open.</p>
      <div className="panel">
        <h3>The findings</h3>
        <ul className="selection-list">
          {selection.findings.map((f) => (
            <li key={f.finding_id}>
              <a href={`#/finding/${f.finding_id}`}>{findingTitle(asFinding(f))}</a>
              <span className="muted small"> · {findingSummary(asFinding(f))}</span>
            </li>
          ))}
        </ul>
        {left.length > 0 ? (
          <p className="leaves-open"><strong>Left open:</strong>{' '}
            {left.map((l, i) => (
              <span key={l.incident_id}>{i > 0 ? '; ' : ''}{l.findings} finding{l.findings === 1 ? '' : 's'} of{' '}
                <a href={`#/incident/${l.incident_id}`}>{l.headline}</a></span>))}
            . They stay open as that incident, to deal with separately.</p>
        ) : (
          <p className="muted small">This is everything open in the incidents these come from.</p>
        )}
      </div>
      {notice && <p className="notice" role="status">{notice} <a href={back}>Back to the entity</a></p>}
      <DecisionPanel sessionId={view.session_id} finding={asFinding(view.finding)} options={view.decision_options}
        onDecided={setNotice} />
    </section>
  );
}
