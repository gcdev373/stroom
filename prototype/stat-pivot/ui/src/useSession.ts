// Session state for one finding: open (or resume) the session, run steps, ask the assistant.
// Sessions are remembered per finding for this browser tab, so back/forward and reloads return to the same trail.
import { useEffect, useState } from 'react';
import { api } from './api';
import type { PivotSpec, SessionView, StepEntry } from './types';

const sessionKey = (id: string) => `statpivot.session.${id}`;

/** Open or resume a session. With an incident id the session is opened through the incident, so the automatic
 * pivots are already in the trail and no model call blocks it. */
export function useSession(findingId: string, incidentId?: string) {
  const [view, setView] = useState<SessionView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);      // the question being answered, shown while we wait

  useEffect(() => {
    let cancelled = false;
    setView(null);
    setError(null);
    // One session per (incident, finding): the focused finding is the one decisions are recorded against.
    const key = sessionKey(incidentId ? `${incidentId}.${findingId}` : findingId);
    const open = () => (incidentId ? api.openIncidentSession(incidentId, findingId) : api.openSession(findingId));
    const existing = sessionStorage.getItem(key);
    const load = existing ? api.getSession(existing).catch(open) : open();
    load.then((v) => {
      if (cancelled) return;
      sessionStorage.setItem(key, v.session_id);
      setView(v);
    }).catch((e) => !cancelled && setError((e as Error).message));
    return () => { cancelled = true; };
  }, [findingId, incidentId]);

  const guard = async <T,>(work: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true);
    setError(null);
    try {
      return await work();
    } catch (e) {
      setError((e as Error).message);
      return undefined;
    } finally {
      setBusy(false);
    }
  };

  /** Run a step; returns the new step's index in the trail's steps (for focusing it). */
  const runStep = (spec: PivotSpec, proposed: boolean) => guard(async () => {
    if (!view) return -1;
    const entry = await api.runStep(view.session_id, spec, proposed);
    const next = { ...view, trail: [...view.trail, entry] };
    setView(next);
    return next.trail.filter((e): e is StepEntry => e.type === 'step').length - 1;
  });

  const ask = (question: string | null) => guard(async () => {
    if (!view) return;
    setAsking(question);
    try {
      setView(await api.ask(view.session_id, question));
    } finally {
      setAsking(null);
    }
  });

  return { view, busy, error, setError, runStep, ask, asking };
}
