// Thin client for the backend API. The analyst's name is sent with every request (prototype identity).
import type { AssessmentStatus, Finding, HealthPeriod, Incident, IncidentView, NewSystem, Ontology, Overview, PivotSpec, Rule, RuleDraft, SessionView, StepEntry } from './types';

const USER_KEY = 'statpivot.user';

export function currentUser(): string | null {
  return sessionStorage.getItem(USER_KEY);
}

export function signIn(name: string): void {
  sessionStorage.setItem(USER_KEY, name);
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  const user = currentUser();
  if (user) headers['X-Statpivot-User'] = user;
  const response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const json = await response.json();
      detail = typeof json.detail === 'string' ? json.detail : JSON.stringify(json.detail);
    } catch {
      // keep the status text
    }
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

export const api = {
  health: () => call<{ engine: string; llm: { mode: string; host: string | null; model: string | null }; data: { start: string; end: string } }>('GET', '/api/health'),
  ontology: () => call<Ontology>('GET', '/api/ontology'),
  overview: () => call<Overview>('GET', '/api/overview'),
  incidents: (category: string | null) => call<Incident[]>('GET', `/api/incidents${category ? `?category=${encodeURIComponent(category)}` : ''}`),
  incident: (id: string, focus?: string | null) =>
    call<IncidentView>('GET', `/api/incidents/${encodeURIComponent(id)}${focus ? `?finding=${encodeURIComponent(focus)}` : ''}`),
  incidentOfFinding: (findingId: string) =>
    call<{ incident_id: string }>('GET', `/api/findings/${encodeURIComponent(findingId)}/incident`),
  startAssessment: (id: string, force = false) => call<AssessmentStatus>('POST', `/api/incidents/${encodeURIComponent(id)}/assessment?force=${force}`),
  assessmentStatus: (id: string) => call<AssessmentStatus>('GET', `/api/incidents/${encodeURIComponent(id)}/assessment`),
  openIncidentSession: (id: string, focus?: string | null) =>
    call<SessionView>('POST', `/api/incidents/${encodeURIComponent(id)}/sessions${focus ? `?finding=${encodeURIComponent(focus)}` : ''}`),
  findings: (includeSuppressed: boolean) => call<Finding[]>('GET', `/api/findings?include_suppressed=${includeSuppressed}`),
  sourceHealth: () => call<{ periods: HealthPeriod[]; hourly: { feed: string; bucket: string; events: number; expected_events: number | null; delay_s: number | null; status: string }[] }>('GET', '/api/source-health'),
  openSession: (findingId: string) => call<SessionView>('POST', '/api/sessions', { finding_id: findingId }),
  getSession: (sessionId: string) => call<SessionView>('GET', `/api/sessions/${encodeURIComponent(sessionId)}`),
  runStep: (sessionId: string, spec: PivotSpec, proposed: boolean) =>
    call<StepEntry>('POST', `/api/sessions/${encodeURIComponent(sessionId)}/steps`, { spec, proposed }),
  ask: (sessionId: string, question: string | null) =>
    call<SessionView>('POST', `/api/sessions/${encodeURIComponent(sessionId)}/ask`, { question }),
  draft: (sessionId: string, decision: string | null) =>
    call<{ draft: RuleDraft; engine: string }>('POST', `/api/sessions/${encodeURIComponent(sessionId)}/draft`, { decision }),
  decide: (sessionId: string, decision: string, rationale: string, rule: Record<string, unknown>, aiDraft: RuleDraft | null) =>
    call<{ decision_id: string; artefact: Record<string, unknown> | null }>('POST',
      `/api/sessions/${encodeURIComponent(sessionId)}/decision`, { decision, rationale, rule, ai_draft: aiDraft }),
  rules: (includeRevoked: boolean) => call<Rule[]>('GET', `/api/rules?include_revoked=${includeRevoked}`),
  revoke: (ruleId: string, reason: string) => call<Rule>('POST', `/api/rules/${encodeURIComponent(ruleId)}/revoke`, { reason }),
  newSystems: () => call<NewSystem[]>('GET', '/api/new-systems'),
  markLive: (system: string, rationale: string, start: string | null, expectedActions: string[]) =>
    call<Rule>('POST', `/api/new-systems/${encodeURIComponent(system)}/live`,
      { rationale, start, expected_actions: expectedActions.length ? expectedActions : null }),
  retrawl: () => call<Record<string, unknown>>('POST', '/api/retrawl'),
};
