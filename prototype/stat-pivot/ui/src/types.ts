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

export interface SessionView {
  session_id: string;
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
