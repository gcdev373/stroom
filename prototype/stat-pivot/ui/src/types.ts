// Shapes returned by the backend API (statpivot/api.py). Kept loose where the backend is the source of truth.

export interface Finding {
  finding_id: string;
  rank: number;
  kind: 'spike' | 'drop' | 'drift' | 'latency' | 'new_value';
  grain: 'hour' | 'day';
  entity_dim: string;
  entity: string;
  action: string;
  measure: string;
  bucket: string;
  value: number;
  expected: number | null;
  lower: number | null;
  upper: number | null;
  z: number | null;
  peer_median: number | null;
  peer_z: number | null;
  source_health: 'ok' | 'degraded' | 'source';
  degraded_feeds: string | null;
  score: number;
  status: 'open' | 'suppressed' | 'rule_exceeded';
  suppressed_by: string | null;
}

export interface SeriesPoint {
  bucket: string;
  value: number | null;
  expected: number | null;
  lower: number | null;
  upper: number | null;
  z?: number | null;
  peer_median?: number | null;
  excluded?: boolean;
}

export interface Series {
  entity_dim: string;
  entity: string;
  action: string;
  measure: string;
  grain: string;
  highlight: string;
  points: SeriesPoint[];
}

export interface Filter { dim: string; op: 'eq' | 'in' | 'ne'; values: string[] }

export interface PivotSpec {
  title: string;
  rationale: string;
  intent: string;
  filters: Filter[];
  window: { anchor: 'finding' | 'absolute'; from_hours: number; to_hours: number; start: string | null; end: string | null };
  measure: string;
  group_by: string[];
  time_grain: 'hour' | 'day' | 'none';
  compare: 'none' | 'baseline' | 'peers';
  view: 'timeline' | 'bar' | 'table';
  limit: number;
}

export interface Hypothesis {
  id: string;
  statement: string;
  kind: 'routine' | 'concerning' | 'data_quality';
  status: 'open' | 'supported' | 'ruled_out';
  evidence: string[];
}

export interface ProposedStep { tests: string[]; spec: PivotSpec }

export interface Assessment {
  headline: string;
  what_happened: string;
  significance: 'low' | 'medium' | 'high';
  hypotheses: Hypothesis[];
  caveats: string[];
  steps: ProposedStep[];
  answer?: string | null;
  error?: boolean;
}

export type Row = Record<string, string | number | boolean | null>;

export interface StepEntry {
  type: 'step';
  at: string;
  step_id: string;
  proposed_by: 'ai' | 'analyst';
  spec: PivotSpec;
  description: string;
  window: { start: string; end: string };
  columns: string[];
  rows: Row[];
  overlay: SeriesPoint[] | null;
  row_count: number;
  ms: number;
  prefetched: boolean;
}

export type TrailEntry =
  | StepEntry
  | { type: 'assessment'; at: string; assessment: Assessment; engine: string }
  | { type: 'question'; at: string; text: string; user: string }
  | { type: 'decision'; at: string; decision: string; rationale: string; user: string; artefact: Record<string, unknown> | null };

export interface HealthPeriod { feed: string; status: string; start: string; end: string; hours: number }

/** A question the analyst asked and the assistant's answer to it. */
export interface Exchange { question: string; answer: string | null; at: string; error: boolean }

/** Several findings chosen to be dealt with together, and what that leaves open. */
export interface SelectionView {
  findings: Pick<Finding, 'finding_id' | 'kind' | 'grain' | 'entity_dim' | 'entity' | 'action' | 'measure' | 'bucket' | 'value' | 'expected' | 'score' | 'source_health'>[];
  primary_finding_id: string;
  leaves_open: { incident_id: string; headline: string; findings: number }[];
}

export interface SessionView {
  session_id: string;
  selection: SelectionView | null;
  conversation: Exchange[];
  finding: Finding;
  series: Series;
  context: {
    source_health: HealthPeriod[];
    recorded_knowledge: { rules: Rule[]; annotations: Record<string, unknown>[] };
    entity_profile: Record<string, unknown>;
    related_findings: Partial<Finding>[];
  };
  engine: 'llm' | 'mock';
  assessment: Assessment | null;
  trail: TrailEntry[];
  decision_options: Record<string, string>;
}

export interface Rule {
  /** The graph nodes (kind:name) this rule is about, so the Rules page can link to them. */
  nodes?: string[];
  /** What the rule is, in words, and the incident it was recorded from. */
  summary?: string;
  incident_id?: string | null;
  rule_id: string;
  version: number;
  kind: string;
  status: string;
  user: string;
  created: string;
  finding_id: string | null;
  reason: string | null;
  body: Record<string, unknown>;
}

export interface NewNormalWindow { weekdays: number[] | null; hours: number[] | null; covers: number; level: number }

export interface NewNormalCandidate {
  scope: { column: string; value: string }[];
  label: string;
  kind: string;
  share: number;
  other_users: number;
  why: string;
  window: string;
  windows: Record<string, NewNormalWindow>;
  observed_per_day: number;
  level: number;
  outside_working_hours: boolean;
  /** What would be tolerated and what would still alert, as sentences: "up to 6 searches a day by u0018, against HR Portal". */
  tolerated: string;
  still_alerts: string;
  /** What the level counts ("searches", "events", "seconds"). */
  unit: string;
  /** daily: most per day; delay: longest a feed may be late (seconds); floor: least a feed may send. */
  level_kind: 'daily' | 'delay' | 'floor';
  per: 'day' | 'hour';
}

/** What a finding's behaviour could be the new normal of, with the assistant's recommendation. */
export interface NewNormalOptions {
  candidates: NewNormalCandidate[];
  advice: { choice: number; window: string; reason: string; question: string | null };
  preview: { days: number; active_days: number; events: number; busiest_day: number; days_over_level: number;
    feed?: string } | null;
  working_hours: { weekdays: number[]; hours: number[] };
  margin: number;
  engine: string;
  /** What the activity was by, from and against: each can be ticked into (or out of) the scope. */
  dimensions: NewNormalDimension[];
}

export interface NewNormalDimension { column: string; name: string; value: string; share: number; values: number }

/** A scope worked out afresh for the dimensions the analyst has ticked. */
export interface NewNormalEvaluation extends NewNormalCandidate {
  /** What each benign outcome would record for the ticked dimensions; ``problem`` says why one cannot be recorded. */
  outcomes: Record<string, { tolerated: string; still_alerts: string; problem: string | null }>;
  chosen: { window: string; level: number; weekdays: number[] | null; hours: number[] | null };
  preview: NewNormalOptions['preview'];
  covers_incident: boolean;
}

/** What a decision other than the new normal would record, in the same words. */
export interface OutcomeExplained {
  tolerated: string; still_alerts: string;
  rule: { ceiling?: number; weekdays?: number[]; hours?: number[] };
}

export interface NewNormalValue {
  scope: { column: string; value: string }[]; level: number; weekdays: number[] | null; hours: number[] | null;
  level_kind: 'daily' | 'delay' | 'floor'; per: 'day' | 'hour';
}

export interface ClosedIncident {
  closure_id: string;
  incident_id: string;
  finding_ids: string[];
  decision: string;
  user: string;
  created: string;
  rationale: string | null;
  summary: string | null;
  rule_id: string | null;
  active: boolean;
  headline: string | null;
}

export interface GraphNode {
  id: string;
  kind: string;
  name: string;
  centre: boolean;
  depth: number;
  events?: number;
  degree?: number;
  first_seen?: string | null;
  last_seen?: string | null;
  hub?: boolean;
  count?: number;
  of?: string;
  members?: string[];
  people?: number;
  open_incidents: number;
  /** Active rules (known behaviours, new normals, live declarations) that are about this node. */
  rules: number;
  /** Notes an analyst left on it: being watched, or a source-quality problem. */
  notes: number;
  /** Its neighbours have been added to the picture by a click. */
  expanded?: boolean;
}

export interface GraphEdge {
  rel: string; source: string; target: string; events: number; recent: boolean; people?: number | null;
  active_days: number | null; first_seen: string | null; last_seen: string | null;
}

/** A thinned graph: the server caps the node count and says what it left out. */
export interface Graph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  centres: string[];
  cap: number;
  omitted: { nodes: number; nodes_by_kind: Record<string, number>; edges: number };
  note: string | null;
}

export interface EntityRule {
  rule_id: string; kind: string; body: Record<string, unknown>; user: string; reason: string | null;
  summary: string; created: string; incident_id: string | null;
}

export interface RuleDetail extends Rule {
  history: Rule[];
  decision: { decision_id: string; decision: string; rationale: string; user: string; created: string } | null;
}

export interface EntityNote {
  annotation_id: string; label: string; note: string | null; user: string; created: string; incident_id: string | null;
}

export interface EntityPage {
  rules?: EntityRule[];
  notes?: EntityNote[];
  kind: string; id: string; events: number; degree: number; first_seen: string | null; last_seen: string | null;
  relationships: { rel: string; other_kind: string; total: number;
    items: { other: string; events: number; active_days: number; first_seen: string; last_seen: string; recent: boolean }[] }[];
  incidents: { incident_id: string; headline: string; concern_level: number; category: string }[];
}

/** A finding as an entity page shows it: why it is related, what state it is in, and the incident and closure it has. */
export interface EntityFinding {
  finding_id: string; kind: Finding['kind']; grain: 'hour' | 'day'; entity_dim: string; entity: string; action: string;
  measure: string; bucket: string; value: number; expected: number | null; score: number; status: string;
  source_health: string; degraded_feeds: string | null; suppressed_by: string | null;
  tier: 'about' | 'incident' | 'context'; why: string; state: 'open' | 'exceeded' | 'closed' | 'suppressed';
  incident_id: string | null; incident_headline: string | null;
  closure: { closure_id: string; decision: string; user: string; created: string; rationale: string | null;
    summary: string | null; rule_id: string | null; active: boolean } | null;
}

/** Earlier activity by the same person that sits behind an incident: one tick adds the whole group to the incident. */
export interface BackgroundGroup {
  key: string; label: string; count: number; first: string; last: string;
  /** How many of its findings are still open, and whether the analyst has added the group to the incident. */
  open: number; added: boolean; findings: EntityFinding[];
}

/** The same, on an incident's own page: every finding (not only the open ones), with how many are closed. */
export interface IncidentBackground {
  key: string; label: string; count: number; first: string; last: string; kind: string; measure: string; action: string;
  added: boolean; closed: number;
  findings: Pick<Finding, 'finding_id' | 'kind' | 'grain' | 'entity_dim' | 'entity' | 'action' | 'measure' | 'bucket' | 'value' | 'expected' | 'source_health'>[];
}

export interface EntityGroup {
  /** Earlier activity behind this incident (its findings are not in ``findings``), each group addable with one tick. */
  background: BackgroundGroup[];
  incident_id: string | null; headline: string; concern_level: number; category: string | null;
  tier: 'about' | 'incident' | 'context'; findings: EntityFinding[];
  /** How many findings the incident has in all (some may not relate to this entity), and the reason all shown share. */
  size: number; why: string | null;
  /** Set when an analyst grouped this incident: grouping any of its findings again moves them out of it. */
  grouped: { group_id: string; title: string | null; user: string } | null;
}

export interface EntityView {
  kind: string; name: string; node: string;
  counts: { open: number; about: number; incident: number; earlier: number; context: number; closed: number; suppressed: number };
  groups: EntityGroup[]; history: EntityFinding[]; history_total: number;
  rules: { rule_id: string; kind: string; reason: string | null; user: string; created: string }[];
  notes: EntityNote[];
  profile: { events: number | null; degree: number | null; first_seen: string | null; last_seen: string | null };
}

export interface EntityRow {
  kind: string; name: string; node: string; open: number; incidents: number; closed: number; suppressed: number;
  top_concern: number; top_score: number;
}

/** An analyst's grouping: these findings are one incident, whatever the automatic grouping made of them. */
export interface IncidentGroup {
  group_id: string; title: string | null; user: string; created: string; auto_headline: string;
  /** How many findings were grouped, and how many of them are still findings now (a re-trawl can drop some). */
  members: number; present: number;
}

export interface EntityHit { kind: string; id: string; events: number; degree: number }

export interface RuleDraft {
  decision: string;
  rationale: string;
  rule: {
    action: string | null; measure: string | null; kind: string | null; ceiling: number | null;
    weekdays: number[] | null; hours: number[] | null; expires_days: number | null; feed: string | null;
  };
}

export interface Ontology {
  dimensions: Record<string, { column: string; kind: string; description: string }>;
  actions: string[];
  stat_entities: string[];
}

// ---- Incidents (statpivot/incidents.py) ----

export interface Contributor {
  user: string; department: string | null; events: number; objects: number; share: number; first: string; last: string;
}

export interface Evidence {
  shape: 'one_actor' | 'few_actors' | 'broad' | 'minor';
  distinct_users: number;
  distinct_objects: number;
  top_share: number;
  events_in_window: number;
  contributors: Contributor[];
  actor: string | null;
  off_hours_score?: number;
  objects_touched?: number;
  new_objects_for_actor?: number;
  objects_peers_never_touch?: number;
  window_hours?: number[];
}

export interface ChangeRecord { time: string; user: string; system: string; description: string | null; near: boolean }

export interface ChainStage { stage: string; time: string; finding_id: string; kind: string; entity: string; what: string }

export interface AttackChain {
  stages: ChainStage[];
  scanner: { host: string; ports: number | null; hosts: number | null } | null;
  targets: string[];
  account: { user: string; from: string | null; failures: number; time: string } | null;
  spray: { address: string; accounts: number } | null;
  commands: string[];
  exfil: { from: string; to: string; connections: number } | null;
  alert: { time: string; received: string; what: string; late_minutes: number } | null;
}

export interface Incident {
  /** Set when an analyst grouped these findings into one incident. */
  group?: IncidentGroup | null;
  /** How many of its findings a decision has closed (some, when the decision covered a selection). */
  closed_count?: number;
  /** The findings that are the event itself, and what a decision on the incident covers (core plus added background). */
  core_finding_ids?: string[];
  effective_finding_ids?: string[];
  incident_id: string;
  rank: number;
  category: string;
  secondary_categories: string[];
  concern_score: number;
  concern_level: number;
  headline: string;
  facts: string[];
  shape: Evidence['shape'];
  actor: string | null;
  actor_department: string | null;
  distinct_users: number;
  top_share: number;
  systems: string[];
  start: string;
  end: string;
  finding_count: number;
  finding_ids: string[];
  primary_finding_id: string;
  source_degraded: boolean;
  status: string;
  change_record: ChangeRecord | null;
  recent_changes: ChangeRecord[];
  evidence: Evidence;
  chain: AttackChain | null;
  event_health: EventHealth | null;
  /** The unhealthy feed periods that overlap the incident. */
  source_periods: HealthPeriod[];
  primary: { kind: string; entity_dim: string; entity: string; action: string; measure: string; bucket: string; grain: string; value: number; expected: number | null; score: number };
}

export interface AutoPivot {
  key: string;
  title: string;
  spec: PivotSpec;
  description: string;
  columns: string[];
  rows: Row[];
  overlay: SeriesPoint[] | null;
  row_count: number;
  ms: number;
  takeaway: string;
  error: string | null;
  auto: true;
}

export interface AssessmentStatus {
  status: 'pending' | 'running' | 'done' | 'error';
  seconds?: number;
  assessment?: Assessment | null;
  error?: string | null;
  engine?: string;
}

export interface StageSummary {
  stage: string; seen: boolean; time: string | null; what: string | null; finding_id: string | null; selectable: boolean;
}

export interface StageChart {
  title: string; grain: 'hour' | 'day'; rows: { bucket: string; series: string; value: number }[];
  /** Every time slot of the incident's window, the same for every stage, so empty slots are on the axis too. */
  buckets: string[]; window: { start: string; end: string };
  series: string[]; flag: string[]; flag_label: string; takeaway: string; description: string;
}

export interface StageView {
  chart: StageChart | null;
  stage: string; seen: boolean; time: string | null; why: string; saw: string | null; looked_for: string | null;
  checked: string | null; pivots: AutoPivot[]; finding_id: string | null; index: number;
  events: { event_time: string; system: string; action: string; type_id: string | null; user_id: string | null;
    src_host: string | null; src_ip: string | null; dest_host: string | null; dest_port: string | null;
    command: string | null; description: string | null }[];
}

export interface IncidentView {
  incident: Incident;
  /** The kill-chain stages of an attack chain, each with whether it was seen and whether it can be opened. */
  stages: StageSummary[] | null;
  /** The feed gaps (silent, low or late periods) this incident is about. */
  gaps: GapView[];
  /** The finding whose chart is shown: the one the analyst clicked, or the incident's primary finding. */
  focus_finding_id: string;
  /** The entities the incident involves, as kind:name, each linking to everything open about it. */
  centres: string[];
  /** Findings of this incident that a decision has closed (a decision over a selection closes only some). */
  closed_finding_ids: string[];
  /** Earlier activity by the same person, as groups the analyst can add to the incident. */
  background: IncidentBackground[];
  series: Series;
  findings: Finding[];
  auto_pivots: AutoPivot[];
  source_health: HealthPeriod[];
  recorded_knowledge: { rules: Rule[]; annotations: Record<string, unknown>[] };
  assessment: AssessmentStatus;
  engine: string;
}

export interface CategoryCard {
  category: string;
  title: string;
  description: string;
  /** 1 = the top row of the overview, 2 = the second row. */
  tier: number;
  open: number;
  high: number;
  degraded: number;
  top: Pick<Incident, 'incident_id' | 'headline' | 'concern_level' | 'concern_score' | 'source_degraded' | 'actor' | 'shape' | 'finding_count'>[];
}

export interface EventHealthItem {
  kind: 'event_quiet' | 'event_drop';
  action: string;
  start: string;
  end: string;
  hours: number;
  actual_events: number;
  expected_events: number;
  ongoing: boolean;
  last_seen: string | null;
  normal_per_weekday: number;
  share_of_normal: number | null;
  system_share_of_normal: number;
}

/** A system that is running but has stopped (or mostly stopped) sending some kinds of event. */
export interface EventHealth { system: string; feed: string | null; items: EventHealthItem[]; still_sending: string[] }

export interface NewSystem {
  system: string;
  status: 'new' | 'live';
  first_seen: string;
  last_seen: string;
  events: number;
  users: number;
  history_days: number;
  baseline_ready: boolean;
  per_day: number;
  feeds: string[];
  devices: string[];
  device_count: number;
  actions: { action: string; events: number; share: number; first_seen: string; users: number }[];
  type_ids: { type_id: string; action: string; events: number; first_seen: string }[];
  object_types: { object_type: string; events: number; distinct_objects: number }[];
  daily: { day: string; events: number; users: number }[];
  top_user: { user: string; share: number } | null;
  sample: { time: string; user: string | null; action: string; type_id: string; object_type: string | null; object_name: string | null; device: string }[];
  notes: string[];
  suggested_live_from: string;
  live_from: string | null;
  held_back: boolean;
}

export interface NewSystemBrief { system: string; first_seen: string; events: number; actions: string[]; status: string }

export interface GapPeriod extends HealthPeriod { incident_id: string | null }

export interface DataGaps { count: number; feeds: number; periods: GapPeriod[] }

export interface Overview {
  categories: CategoryCard[]; source_health: HealthPeriod[]; new_systems: NewSystemBrief[]; data_gaps: DataGaps;
}

/** An unhealthy feed period an incident is about, with the feed's hourly series around it. */
export interface GapView extends HealthPeriod {
  events: number; expected_events: number; peak_delay_s: number | null; expected_delay_s: number | null;
  series: Series;
  /** Findings marked "cannot see" because of this gap. */
  dependent: { count: number; items: { finding_id: string; entity: string; action: string; measure: string; kind: string; bucket: string }[] };
}
