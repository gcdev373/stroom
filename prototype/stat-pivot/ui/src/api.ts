// Thin client for the backend API. The analyst's name is sent with every request (prototype identity).
import type { AssessmentStatus, Finding, HealthPeriod, ClosedIncident, EntityHit, EntityRow, EntityView, StageView, EntityPage, Graph, Incident, IncidentView, NewNormalEvaluation, NewNormalOptions, NewSystem, OutcomeExplained, Ontology, Overview, PivotSpec, Rule, RuleDetail, RuleDraft, SessionView, StepEntry } from './types';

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
    call<{ decision_id: string; artefact: Record<string, unknown> | null; closure?: { incident_id: string } | null }>('POST',
      `/api/sessions/${encodeURIComponent(sessionId)}/decision`, { decision, rationale, rule, ai_draft: aiDraft }),
  rules: (includeRevoked: boolean) => call<Rule[]>('GET', `/api/rules?include_revoked=${includeRevoked}`),
  setBackground: (incidentId: string, group: string, include: boolean) =>
    call<{ incident_id: string; group: string; added: boolean; covers: string[] }>('POST',
      `/api/incidents/${encodeURIComponent(incidentId)}/background`, { group, include }),
  openSelection: (findingIds: string[]) => call<SessionView>('POST', '/api/selections', { finding_ids: findingIds }),
  groupFindings: (findingIds: string[], title: string | null) =>
    call<{ group_id: string; incident_id: string; changed: string[]; replaced_incidents: string[] }>('POST', '/api/groups',
      { finding_ids: findingIds, title }),
  renameGroup: (groupId: string, title: string | null) =>
    call<{ group_id: string; title: string | null }>('PATCH', `/api/groups/${encodeURIComponent(groupId)}`, { title }),
  ungroup: (groupId: string) =>
    call<{ group_id: string; finding_ids: string[]; incident_ids: string[] }>('DELETE', `/api/groups/${encodeURIComponent(groupId)}`),
  entityList: (kind: string | null, includeQuiet: boolean, q: string) =>
    call<{ entities: EntityRow[]; kinds: { kind: string; with_open: number }[] }>('GET',
      `/api/entity-views?include_quiet=${includeQuiet}&q=${encodeURIComponent(q)}${kind ? `&kind=${encodeURIComponent(kind)}` : ''}`),
  entityView: (kind: string, name: string) =>
    call<EntityView>('GET', `/api/entity-views/${encodeURIComponent(kind)}/${encodeURIComponent(name)}`),
  rule: (ruleId: string) => call<RuleDetail>('GET', `/api/rules/${encodeURIComponent(ruleId)}`),
  revoke: (ruleId: string, reason: string) => call<Rule>('POST', `/api/rules/${encodeURIComponent(ruleId)}/revoke`, { reason }),
  /** ``quick`` returns the options at once with a rule-based recommendation; without it the engine is asked too. */
  newNormal: (sessionId: string, quick = false) =>
    call<NewNormalOptions>('GET', `/api/sessions/${encodeURIComponent(sessionId)}/new-normal${quick ? '?quick=true' : ''}`),
  /** Any combination of the ticked dimensions, worked out afresh (``custom`` carries the analyst's own level and hours). */
  newNormalEvaluate: (sessionId: string, scope: { column: string; value: string }[], window: string | null,
    custom: { level: number; weekdays: number[] | null; hours: number[] | null } | null) =>
    call<NewNormalEvaluation>('POST', `/api/sessions/${encodeURIComponent(sessionId)}/new-normal/evaluate`,
      { scope, window, custom }),
  explainOutcome: (sessionId: string, decision: string, rule: Record<string, unknown>) =>
    call<OutcomeExplained>('POST', `/api/sessions/${encodeURIComponent(sessionId)}/outcome/explain`, { decision, rule }),
  newNormalPreview: (sessionId: string, scope: { column: string; value: string }[], weekdays: number[] | null,
    hours: number[] | null, level: number) =>
    call<NonNullable<NewNormalOptions['preview']>>('POST', `/api/sessions/${encodeURIComponent(sessionId)}/new-normal/preview`,
      { scope, weekdays, hours, level }),
  graph: (centres: string[], incident: string | null, depth: number, cap: number, days: number | null, rels: string[],
    expand: string[] = []) => {
    const q = new URLSearchParams();
    centres.forEach((c) => q.append('centre', c));
    if (incident) q.set('incident', incident);
    q.set('depth', String(depth));
    q.set('cap', String(cap));
    if (days) q.set('days', String(days));
    rels.forEach((r) => q.append('rels', r));
    expand.forEach((x) => q.append('expand', x));
    return call<Graph>('GET', `/api/graph?${q.toString()}`);
  },
  estate: () => call<Graph>('GET', '/api/graph/estate'),
  entities: (q: string, kind: string | null) =>
    call<EntityHit[]>('GET', `/api/entities?q=${encodeURIComponent(q)}${kind ? `&kind=${encodeURIComponent(kind)}` : ''}`),
  entity: (kind: string, name: string) =>
    call<EntityPage>('GET', `/api/entities/${encodeURIComponent(kind)}/${encodeURIComponent(name)}`),
  stage: (incidentId: string, stage: string) =>
    call<StageView>('GET', `/api/incidents/${encodeURIComponent(incidentId)}/stages/${encodeURIComponent(stage)}`),
  closed: () => call<ClosedIncident[]>('GET', '/api/closed'),
  newSystem: (name: string) => call<NewSystem>('GET', `/api/new-systems/${encodeURIComponent(name)}`),
  newSystems: () => call<NewSystem[]>('GET', '/api/new-systems'),
  markLive: (system: string, rationale: string, start: string | null, expectedActions: string[]) =>
    call<Rule>('POST', `/api/new-systems/${encodeURIComponent(system)}/live`,
      { rationale, start, expected_actions: expectedActions.length ? expectedActions : null }),
  retrawl: () => call<Record<string, unknown>>('POST', '/api/retrawl'),
};
