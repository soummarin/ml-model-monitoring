import { LevelIcon } from ".";
import { VERDICTS } from "../lib/format";

export function VerdictMark({ verdict }: { verdict: string }) {
  const drifted = verdict === "drift" || verdict === "missingness_drift";
  const partial = verdict === "significant_but_small" || verdict === "large_but_uncertain";
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <LevelIcon
        level={drifted ? 3 : partial ? 2 : verdict === "stable" ? 1 : 0}
        color={drifted ? "var(--critical)" : partial ? "var(--line-strong)" : "var(--good)"}
      />
      {VERDICTS[verdict]}
    </span>
  );
}
