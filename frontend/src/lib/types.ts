export type Role = "admin" | "engineer" | "viewer" | "ingest";
export type Task = "classification" | "regression";
export type Health = "healthy" | "warning" | "critical" | "insufficient_data";
export type Severity = "warning" | "critical";
export type Metrics = Record<string, number | null>;

export interface User {
  id: string;
  email: string;
  role: Role;
  is_active: boolean;
  created_at: string;
}
export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  role: Role;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}
export interface MonitoringConfig {
  window_hours: number;
  min_samples: number;
  min_labels: number;
  alpha: number;
  psi_threshold: number;
  js_threshold: number;
  missing_delta: number;
  primary_metric: string | null;
  positive_class: string | null;
  iqr_multiplier: number;
  isolation_forest: boolean;
  isolation_quantile: number;
  low_confidence: number | null;
}
export interface Version {
  id: string;
  model_id: string;
  version: string;
  model_type: string;
  algorithm: string;
  framework: string;
  framework_version: string;
  is_active: boolean;
  reference_dataset_id: string;
  class_labels: string[] | null;
  training_metadata: Record<string, unknown>;
  artifact: {
    format: string;
    sha256: string;
    size_bytes: number;
    estimator: string;
    filename: string;
  } | null;
  created_at: string;
}
export interface Model {
  id: string;
  name: string;
  description: string;
  task_type: Task;
  is_active: boolean;
  config: MonitoringConfig;
  created_at: string;
  versions: Version[];
}
export interface Dataset {
  id: string;
  model_id: string;
  version_id: string | null;
  name: string;
  kind: "reference" | "production";
  filename: string;
  sha256: string;
  size_bytes: number;
  row_count: number;
  column_count: number;
  created_at: string;
}
export interface Summary {
  count: number;
  mean: number;
  std: number;
  min: number;
  p5: number;
  p25: number;
  p50: number;
  p75: number;
  p95: number;
  max: number;
}
export interface ColumnProfile {
  name: string;
  role: string;
  kind: "numeric" | "categorical";
  missing: number;
  missing_share: number;
  distinct: number;
  summary?: Summary | null;
  histogram?: { edges: number[]; counts: number[] };
  top_values?: { value: string; count: number }[];
}
export interface DatasetDetail extends Dataset {
  schema: { features: { name: string; kind: string }[]; target: string | null };
  profile: {
    columns: ColumnProfile[];
    duplicate_rows: number;
    missing_cells: number;
    warnings: string[];
  };
}
export interface Prediction {
  id: number;
  prediction_id: string;
  version_id: string;
  occurred_at: string;
  features: Record<string, string | number | null>;
  predicted: string | number | null;
  confidence: number | null;
  actual: string | number | null;
  actual_at: string | null;
  latency_ms: number | null;
  metadata: Record<string, unknown>;
  source: string;
  ingested_at: string;
}
export interface Primary {
  metric: string;
  value: number;
  baseline: number;
  degradation: number;
  ci95: [number, number] | null;
  outside_noise: boolean | null;
}
export interface Evaluation {
  metrics: Metrics;
  notes: Record<string, string>;
  positive_class?: string | null;
  average?: string;
  confusion_matrix?: { labels: string[]; matrix: number[][] };
  per_class?: { label: string; precision: number; recall: number; f1: number; support: number }[];
  roc_curve?: [number, number][];
  pr_curve?: [number, number][];
  average_precision?: number;
  positive_rate?: number;
  residuals?: {
    bias: number;
    summary: Summary;
    histogram: { edges: number[]; counts: number[] };
    sample: [number, number][];
  };
}
export interface Latency {
  count: number;
  mean: number;
  p50: number;
  p95: number;
  p99: number;
}
export type EvaluationStatus = "evaluated" | "labels_unavailable" | "insufficient_labels";
export interface Performance {
  status: EvaluationStatus;
  reason: string | null;
  predictions: number;
  evaluated_rows: number;
  labeled: number;
  min_labels: number;
  primary_metric: string;
  result: Evaluation | null;
  primary: Primary | null;
  baseline: { metrics: Metrics; rows: number; source: string } | null;
  latency: Latency | null;
  trend: { start: string; predictions: number; labeled: number; metrics: Metrics | null }[];
}
export interface Finding {
  kind: string;
  severity: Severity;
  message: string;
}
export type Verdict =
  | "drift"
  | "missingness_drift"
  | "significant_but_small"
  | "large_but_uncertain"
  | "stable"
  | "insufficient_data";
export interface DriftResult {
  kind: "numeric" | "categorical";
  verdict: Verdict;
  test: string | null;
  test_reason: string;
  statistic?: number | null;
  p_value: number | null;
  p_adjusted?: number;
  effect: number | null;
  effect_metric: "psi" | "js_distance" | null;
  effect_threshold?: number;
  psi?: number;
  js_distance?: number;
  significant: boolean | null;
  practical: boolean | null;
  missing_reference: number;
  missing_current: number;
  n_reference: number;
  n_current: number;
  histogram?: { edges: number[]; reference: number[]; current: number[] };
  categories?: { name: string; reference: number; current: number }[];
  unseen_categories?: string[];
  reference_summary?: Summary;
  current_summary?: Summary;
}
export interface FeatureDrift {
  feature: string;
  verdict: Verdict;
  drifted: boolean;
  result: DriftResult;
}
export interface Run {
  id: string;
  version_id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  trigger: string;
  window_start: string;
  window_end: string;
  created_at: string;
  finished_at: string | null;
  error: string | null;
  health: Health | null;
  n_predictions: number | null;
  n_labeled: number | null;
  findings: Finding[] | null;
  performance: {
    status: EvaluationStatus;
    reason: string | null;
    primary: Primary | null;
    result: Evaluation | null;
  } | null;
  data_drift: {
    features: number;
    evaluated: number;
    drifted: number;
    share: number | null;
    top_features: string[];
    status: string;
  } | null;
  prediction_drift: {
    status: string;
    reason: string | null;
    prediction: DriftResult | null;
    confidence: DriftResult | null;
  } | null;
  anomaly_summary: {
    count: number;
    evaluated: number;
    rate: number | null;
    stored: number;
    by_rule: Record<string, number>;
    by_feature: Record<string, number>;
    isolation_forest?: { cutoff?: number; flagged?: number; skipped?: string } | null;
  } | null;
}
export interface Anomaly {
  id: number;
  score: number;
  reasons: {
    rule: string;
    feature: string | null;
    message: string;
    contributors?: { feature: string; value: unknown; score_drop: number }[];
  }[];
  prediction: Prediction;
}
export interface Alert {
  id: string;
  model_id: string;
  model_name: string;
  version_id: string;
  version: string;
  run_id: string | null;
  kind: string;
  severity: Severity;
  status: "open" | "acknowledged" | "resolved";
  message: string;
  evidence: Record<string, unknown>;
  occurrences: number;
  created_at: string;
  last_seen_at: string;
}
export interface AlertDetail extends Alert {
  events: { event: string; actor: string; note: string; created_at: string }[];
}
export interface AlertRule {
  id: string;
  kind: string;
  severity: Severity;
  threshold: number;
  enabled: boolean;
}
export type Importance =
  | {
      status: "available";
      explainer: string;
      output: string;
      rows: number;
      max_additivity_error: number;
      features: { feature: string; importance: number; share: number }[];
    }
  | { status: "no_artifact" | "unsupported"; reason: string };
export type LocalExplanation =
  | {
      status: "available";
      explainer: string;
      output: string;
      explained_class: string | null;
      base_value: number;
      model_output: number;
      artifact_prediction: string | number;
      matches_recorded_prediction: boolean;
      contributions: { feature: string; value: string | number | null; contribution: number }[];
    }
  | { status: "no_artifact" | "unsupported"; reason: string };
export interface HistoryPoint {
  run_id: string;
  window_start: string;
  window_end: string;
  health: Health;
  predictions: number;
  labeled: number;
  primary: Primary | null;
  drift_share: number | null;
  drifted: number | null;
  anomaly_rate: number | null;
  finding_count: number;
}
export interface Overview {
  generated_at: string;
  versions: {
    model_id: string;
    model: string;
    task_type: Task;
    version_id: string;
    version: string;
    algorithm: string;
    active: boolean;
    last_prediction_at: string | null;
    history: HistoryPoint[];
  }[];
  alerts: Record<"open" | "acknowledged" | "resolved", number>;
  health: Record<Health, number>;
  predictions_24h: number;
  queued_runs: number;
}
export interface CompareSide {
  version_id: string;
  version: string;
  algorithm: string;
  predictions: number;
  labeled: number;
  metrics: Metrics | null;
  latency: Latency | null;
  drift: {
    window_end: string;
    share: number | null;
    drifted: number | null;
    prediction_effect: number | null;
    anomaly_rate: number | null;
  } | null;
  importance: Importance;
}
export interface Comparison {
  task_type: Task;
  a: CompareSide;
  b: CompareSide;
  paired: {
    metric: string;
    lower_is_better: boolean;
    rows: number;
    a: number;
    b: number;
    difference: number;
    ci95: [number, number];
    conclusive: boolean;
    agreement: number | null;
  } | null;
  prediction_distribution:
    | { kind: "numeric"; edges: number[]; a: number[]; b: number[] }
    | { kind: "categorical"; labels: string[]; a: number[]; b: number[] }
    | null;
}
export interface ReportContent {
  model: { id: string; name: string };
  version: { id: string; version: string };
  window: { start: string; end: string };
  health: Health;
  findings: Finding[];
  predictions: number;
  labeled: number;
  performance: {
    status: EvaluationStatus;
    reason: string | null;
    metrics: Metrics | null;
    baseline: { metrics: Metrics } | null;
    primary: Primary | null;
  };
  data_drift: { drifted: number; evaluated: number };
  features: {
    feature: string;
    verdict: Verdict;
    drifted: boolean;
    test: string | null;
    effect: number | null;
    effect_metric: string | null;
    p_adjusted: number | null;
    missing_reference: number;
    missing_current: number;
  }[];
  anomalies: {
    count: number;
    rate: number | null;
    examples: { prediction_id: string; reasons: string[] }[];
  };
  version_comparison: {
    version: string;
    health: Health;
    metrics: Metrics | null;
    drift_share: number | null;
    latency_p95: number | null;
  }[];
  suggestions: string[];
}
export interface Report {
  id: string;
  run_id: string;
  created_by: string;
  created_at: string;
  content: ReportContent;
}
export interface IngestionFailure {
  id: string;
  version_id: string | null;
  source: string;
  reason: string;
  created_at: string;
}
export interface Page<T> {
  items: T[];
  total: number;
}
