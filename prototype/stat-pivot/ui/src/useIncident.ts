// Incident state: the instant view first, then the assessment, polled while the model works.
// The page never waits for the model; the assessment arrives when it is ready (or reports why it could not).
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api';
import type { AssessmentStatus, IncidentView, SessionView } from './types';

const POLL_MS = 1500;

export function useIncident(incidentId: string, focus: string | null = null) {
  const [view, setView] = useState<IncidentView | null>(null);
  const [assessment, setAssessment] = useState<AssessmentStatus>({ status: 'pending' });
  const [session, setSession] = useState<SessionView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<number | null>(null);

  const stop = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
  };

  const poll = useCallback((id: string) => {
    stop();
    api.assessmentStatus(id).then((status) => {
      setAssessment(status);
      if (status.status === 'running' || status.status === 'pending') {
        timer.current = window.setTimeout(() => poll(id), POLL_MS);
      }
    }).catch((e) => setError((e as Error).message));
  }, []);

  const start = useCallback((force = false) => {
    setAssessment({ status: 'running', seconds: 0 });
    api.startAssessment(incidentId, force).then((status) => {
      setAssessment(status);
      if (status.status === 'running') timer.current = window.setTimeout(() => poll(incidentId), POLL_MS);
    }).catch((e) => {
      setAssessment({ status: 'error', error: (e as Error).message });
    });
  }, [incidentId, poll]);

  useEffect(() => {
    let cancelled = false;
    setView(null);
    setSession(null);
    setError(null);
    setAssessment({ status: 'pending' });
    api.incident(incidentId, focus).then((v) => {
      if (cancelled) return;
      setView(v);
      setAssessment(v.assessment);
      if (v.assessment.status === 'done') return;          // already assessed: nothing to start
      start();                                             // asynchronous: the page is already on screen
    }).catch((e) => !cancelled && setError((e as Error).message));
    return () => { cancelled = true; stop(); };
  }, [incidentId, focus, start]);

  /** Open a triage session (steps, questions, decision) seeded with the automatic pivots. */
  const openSession = useCallback(async () => {
    try {
      setSession(await api.openIncidentSession(incidentId, focus));
    } catch (e) {
      setError((e as Error).message);
    }
  }, [incidentId, focus]);

  /** Reload the incident's view (after a rename, say) without touching its assessment. */
  const reload = useCallback(() => {
    api.incident(incidentId, focus).then(setView).catch((e) => setError((e as Error).message));
  }, [incidentId, focus]);

  return { view, assessment, session, error, restart: () => start(true), openSession, reload };
}
