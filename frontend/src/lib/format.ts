export const METRIC_ORDER = [
  "accuracy",
  "precision",
  "recall",
  "f1",
  "roc_auc",
  "mae",
  "mse",
  "rmse",
  "r2",
];
const METRIC_NAMES: Record<string, string> = {
  accuracy: "Accuracy",
  precision: "Precision",
  recall: "Recall",
  f1: "F1",
  roc_auc: "ROC AUC",
  mae: "MAE",
  mse: "MSE",
  rmse: "RMSE",
  r2: "R²",
};
export const metricName = (m: string) => METRIC_NAMES[m] ?? m;
export const lowerIsBetter = (m: string) => ["mae", "mse", "rmse"].includes(m);
export const orderedMetrics = (m: Record<string, unknown>) => METRIC_ORDER.filter((k) => k in m);

export function num(v: number | null | undefined, digits = 3): string {
  if (v == null || Number.isNaN(v)) return "n/a";
  const a = Math.abs(v);
  if (a !== 0 && a < 0.0005) return v.toExponential(1);
  const max = a >= 1000 ? 0 : a >= 100 ? 1 : a >= 10 ? 2 : digits;
  // Fixed decimals keep columns aligned; whole numbers stay whole.
  const min = Number.isInteger(v) ? 0 : max;
  return v
    .toLocaleString("en", { minimumFractionDigits: min, maximumFractionDigits: max })
    .replace("-", "−");
}
export const pct = (v: number | null | undefined, digits = 1) =>
  v == null ? "n/a" : `${(v * 100).toFixed(digits)}%`;
export const int = (v: number | null | undefined) => (v == null ? "n/a" : v.toLocaleString("en"));
export const pValue = (p: number | null | undefined) =>
  p == null ? "n/a" : p < 0.001 ? "< 0.001" : p.toFixed(3);
export const bytes = (n: number) =>
  n > 1 << 20 ? `${(n / (1 << 20)).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;

const D = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });
const DT = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
});
export const day = (s: string | number) => D.format(new Date(s));
export const dateTime = (s: string) => DT.format(new Date(s));
export const windowLabel = (a: string, b: string) => `${dateTime(a)} to ${dateTime(b)}`;

export function ago(s: string | null): string {
  if (!s) return "never";
  const m = (Date.now() - new Date(s).getTime()) / 60000;
  if (m < 1) return "just now";
  if (m < 60) return `${Math.floor(m)} min ago`;
  if (m < 60 * 48) return `${Math.floor(m / 60)} h ago`;
  return `${Math.floor(m / 1440)} days ago`;
}

export const words = (s: string) => {
  const t = s.replaceAll("_", " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
};

export const VERDICTS: Record<string, string> = {
  drift: "Drift",
  missingness_drift: "Missing values changed",
  significant_but_small: "Real but small",
  large_but_uncertain: "Large but uncertain",
  stable: "Stable",
  insufficient_data: "Not enough data",
};
export const TESTS: Record<string, string> = {
  kolmogorov_smirnov: "Kolmogorov-Smirnov",
  chi_square: "Chi-square",
  fisher_exact: "Fisher's exact",
};
export const EFFECTS: Record<string, string> = { psi: "PSI", js_distance: "JS distance" };

/** A feature value or prediction as text. */
export const show = (v: unknown) =>
  v == null
    ? "missing"
    : typeof v === "number"
      ? v.toLocaleString("en", { maximumFractionDigits: 3, useGrouping: false })
      : String(v);
