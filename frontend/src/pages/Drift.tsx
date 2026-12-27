import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import { OverlapHistogram, PairedBars } from "../charts";
import { api } from "../lib/api";
import { EFFECTS, int, num, pct, pValue, TESTS, windowLabel } from "../lib/format";
import { useAction, useParamsState, useUser } from "../lib/hooks";
import type { DriftResult, FeatureDrift, Report, Run } from "../lib/types";
import {
  Button,
  Dialog,
  Empty,
  ErrorNote,
  Facts,
  Loaded,
  Section,
  SeverityMark,
  Skeleton,
  Table,
} from "../ui";
import { VerdictMark } from "../ui/Verdict";
import { RunMonitoring, RunPicker, VersionScope } from "../ui/VersionScope";

export function Drift() {
  return (
    <VersionScope
      title="Data drift"
      intro="Compares production inputs with the reference data. A feature drifts only when the change is statistically significant and large enough to matter."
      actions={(x) => <RunMonitoring picked={x} />}
    >
      {(x) => <RunPicker picked={x}>{(run) => <RunView key={run.id} run={run} />}</RunPicker>}
    </VersionScope>
  );
}

function RunView({ run }: { run: Run }) {
  const { canEdit } = useUser();
  const go = useNavigate();
  const [params, set] = useParamsState();
  const [evidently, setEvidently] = useState(false);
  const features = useQuery({
    queryKey: ["features", run.id],
    queryFn: () => api.get<FeatureDrift[]>(`/runs/${run.id}/features`),
  });
  const report = useAction(() => api.post<Report>(`/runs/${run.id}/reports`), [["reports"]]);
  const pd = run.prediction_drift;
  return (
    <>
      <Section
        title="Findings"
        actions={
          <div className="flex flex-wrap gap-2">
            <Button disabled={!run.n_predictions} onClick={() => setEvidently(true)}>
              Open Evidently report
            </Button>
            {canEdit && (
              <Button
                busy={report.isPending}
                onClick={() =>
                  report.mutate(undefined, { onSuccess: (r) => void go(`/reports?id=${r.id}`) })
                }
              >
                Create report
              </Button>
            )}
          </div>
        }
      >
        <ErrorNote error={report.error} />
        {run.findings?.length ? (
          <ul className="space-y-2">
            {run.findings.map((f) => (
              <li key={f.kind} className="grid gap-x-4 sm:grid-cols-[6rem_1fr]">
                <SeverityMark severity={f.severity} />
                {f.message}
              </li>
            ))}
          </ul>
        ) : (
          <p>
            {run.health === "insufficient_data"
              ? "This window has too few predictions to evaluate."
              : "No enabled check was violated in this window."}
          </p>
        )}
      </Section>
      <Section
        title="Features"
        note={
          run.data_drift &&
          `${run.data_drift.drifted} of ${run.data_drift.evaluated} evaluated features drifted`
        }
      >
        <Loaded query={features} rows={8}>
          {(rows) => {
            const f = rows.find((r) => r.feature === params.get("feature")) ?? rows[0];
            return (
              <div className="grid items-start gap-x-10 gap-y-6 xl:grid-cols-[11fr_9fr]">
                <div className="max-h-[36rem] min-w-0 overflow-y-auto">
                  <Table
                    inset
                    label="Features"
                    rows={rows}
                    rowKey={(r) => r.feature}
                    selected={f?.feature}
                    onSelect={(r) => set({ feature: r.feature })}
                    columns={[
                      { key: "f", head: "Feature", cell: (r) => r.feature },
                      {
                        key: "v",
                        head: "Verdict",
                        cell: (r) => <VerdictMark verdict={r.verdict} />,
                      },
                      {
                        key: "e",
                        head: "Effect",
                        num: true,
                        cell: ({ result: x }) =>
                          x.effect_metric ? `${EFFECTS[x.effect_metric]} ${num(x.effect)}` : "n/a",
                      },
                      {
                        key: "p",
                        head: "Adjusted p",
                        num: true,
                        cell: (r) => pValue(r.result.p_adjusted),
                      },
                      {
                        key: "m",
                        head: "Missing",
                        num: true,
                        cell: (r) => pct(r.result.missing_current),
                      },
                    ]}
                  />
                </div>
                {f && <DriftDetail name={f.feature} r={f.result} />}
              </div>
            );
          }}
        </Loaded>
      </Section>
      <Section title="Predictions" note="The model's own output, compared the same way">
        {pd?.prediction?.test ? (
          <div className="grid gap-10 lg:grid-cols-2">
            <DriftDetail name="Predicted value" r={pd.prediction} />
            {pd.confidence?.test && <DriftDetail name="Confidence" r={pd.confidence} />}
          </div>
        ) : (
          <Empty title="Prediction drift was not evaluated">{pd?.reason}</Empty>
        )}
      </Section>
      <Dialog
        wide
        title={`Evidently report, ${windowLabel(run.window_start, run.window_end)}`}
        open={evidently}
        onClose={() => setEvidently(false)}
      >
        <Evidently runId={run.id} />
      </Dialog>
    </>
  );
}

function DriftDetail({ name, r }: { name: string; r: DriftResult }) {
  const facts: [string, string][] = [["Test", r.test ? TESTS[r.test]! : "None"]];
  if (r.effect_metric)
    facts.push(
      ["Significant", `${r.significant ? "Yes" : "No"}, adjusted p ${pValue(r.p_adjusted)}`],
      [
        "Large enough",
        `${r.practical ? "Yes" : "No"}, ${EFFECTS[r.effect_metric]} ${num(r.effect)} against a limit of ${num(r.effect_threshold)}`,
      ],
    );
  facts.push(
    [
      "Missing",
      `${pct(r.missing_reference)} in reference, ${pct(r.missing_current)} in production`,
    ],
    ["Values", `${int(r.n_reference)} reference, ${int(r.n_current)} production`],
  );
  if (r.unseen_categories?.length) facts.push(["New categories", r.unseen_categories.join(", ")]);
  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <h3 className="font-semibold">{name}</h3>
        <VerdictMark verdict={r.verdict} />
      </div>
      {r.histogram && (
        <OverlapHistogram
          label={`${name}: reference and production distributions`}
          edges={r.histogram.edges}
          base={r.histogram.reference}
          over={r.histogram.current}
          names={["Reference", "Production"]}
        />
      )}
      {r.categories && (
        <PairedBars
          label={`${name}: category shares`}
          names={["Reference", "Production"]}
          rows={r.categories
            .slice(0, 10)
            .map((c) => ({ name: c.name, a: c.reference, b: c.current }))}
        />
      )}
      <Facts items={facts} />
      <p className="text-muted max-w-[62ch]">{r.test_reason}</p>
    </div>
  );
}

function Evidently({ runId }: { runId: string }) {
  const [loaded, setLoaded] = useState(false);
  const link = useQuery({
    queryKey: ["evidently", runId],
    queryFn: () => api.post<{ url: string }>(`/runs/${runId}/evidently-link`),
    staleTime: 0,
    gcTime: 0, // the link expires after five minutes
    refetchOnWindowFocus: false,
  });
  if (link.error) return <ErrorNote error={link.error} onRetry={() => void link.refetch()} />;
  return (
    <>
      {!loaded && <Skeleton rows={8} />}
      {link.data && (
        // No allow-same-origin: the report's scripts cannot reach this app or its session.
        <iframe
          title="Evidently drift report"
          sandbox="allow-scripts"
          src={link.data.url}
          onLoad={() => setLoaded(true)}
          className={loaded ? "h-[74vh] w-full bg-white" : "h-0 w-full"}
        />
      )}
    </>
  );
}
