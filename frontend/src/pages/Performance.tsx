import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { CurveChart, Histogram, ResidualScatter, TrendChart } from "../charts";
import { api } from "../lib/api";
import { dateTime, day, int, metricName, num, orderedMetrics, pct } from "../lib/format";
import { useParamsState, type Picked } from "../lib/hooks";
import type { Evaluation, Performance as Data } from "../lib/types";
import { Empty, Facts, Loaded, Section, Select, Table } from "../ui";
import { RunMonitoring, VersionScope } from "../ui/VersionScope";

const PERIODS = [
  { value: "1", label: "Last 24 hours" },
  { value: "7", label: "Last 7 days" },
  { value: "14", label: "Last 14 days" },
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
];
const BUCKETS = [
  { value: "hour", label: "By hour" },
  { value: "day", label: "By day" },
  { value: "week", label: "By week" },
];

export function PerformancePage() {
  return (
    <VersionScope
      title="Performance"
      intro="Measured against ground truth. Periods without enough labels show no score."
      actions={(x) => <RunMonitoring picked={x} />}
    >
      {(x) => <View picked={x} />}
    </VersionScope>
  );
}

function View({ picked }: { picked: Picked }) {
  const { model, version } = picked;
  const [params, set] = useParamsState();
  const weekly = model.config.window_hours > 24;
  const days = params.get("days") ?? (weekly ? "90" : "14");
  const bucket = params.get("bucket") ?? (weekly ? "week" : "day");
  // Fixed when the page opens, so a re-render does not start a new query.
  const [now] = useState(() => Date.now());
  const q = useQuery({
    queryKey: ["performance", version.id, days, bucket, now],
    queryFn: () =>
      api.get<Data>(`/versions/${version.id}/performance`, {
        start: new Date(now - Number(days) * 86400_000).toISOString(),
        end: new Date(now).toISOString(),
        bucket,
      }),
    placeholderData: keepPreviousData,
  });
  const requested = params.get("metric") ?? "";
  return (
    <>
      <div className="flex flex-wrap gap-3">
        <Select
          label="Period"
          hideLabel
          value={days}
          options={PERIODS}
          onChange={(e) => set({ days: e.target.value })}
        />
        <Select
          label="Grouping"
          hideLabel
          value={bucket}
          options={BUCKETS}
          onChange={(e) => set({ bucket: e.target.value })}
        />
      </div>
      <Loaded query={q} rows={8}>
        {(d) => {
          // A metric chosen for a classifier does not exist for a regressor.
          const known = d.baseline?.metrics ?? d.result?.metrics ?? {};
          const chosen = requested in known ? requested : model.config.primary_metric!;
          return (
            <>
              <Scores d={d} chosen={chosen} onChoose={(m) => set({ metric: m })} />
              <Section
                title={`${metricName(chosen)} over time`}
                note="A gap means there were too few labels"
              >
                {d.trend.length === 0 ? (
                  <Empty title="No predictions in this period">
                    Choose a longer period or send predictions.
                  </Empty>
                ) : (
                  <TrendChart
                    label={`${metricName(chosen)} over time`}
                    name={metricName(chosen)}
                    baseline={d.baseline?.metrics[chosen]}
                    points={d.trend.map((t) => ({
                      x: bucket === "hour" ? dateTime(t.start) : day(t.start),
                      y: t.metrics?.[chosen] ?? null,
                      detail: [
                        ["Predictions", int(t.predictions)],
                        ["Labeled", int(t.labeled)],
                      ],
                    }))}
                  />
                )}
              </Section>
              {d.result && <Breakdown r={d.result} />}
              {d.latency && (
                <Section title="Inference latency" note={`${int(d.latency.count)} measured`}>
                  <Facts
                    items={[
                      ["Median", `${num(d.latency.p50)} ms`],
                      ["95th percentile", `${num(d.latency.p95)} ms`],
                      ["99th percentile", `${num(d.latency.p99)} ms`],
                    ]}
                  />
                </Section>
              )}
            </>
          );
        }}
      </Loaded>
    </>
  );
}

function Scores(p: { d: Data; chosen: string; onChoose: (m: string) => void }) {
  const { result, baseline, primary, ...d } = p.d;
  if (!result)
    return (
      <Section title="Scores">
        <Empty
          title={
            d.status === "labels_unavailable"
              ? "Labels are not available for this period"
              : "Too few labels to score"
          }
        >
          {d.reason} {int(d.predictions)} predictions were recorded.
        </Empty>
      </Section>
    );
  return (
    <Section
      title="Scores"
      note={`${int(d.labeled)} of ${int(d.evaluated_rows)} predictions have ground truth`}
    >
      <Table
        label="Scores"
        rows={orderedMetrics(result.metrics)}
        rowKey={(m) => m}
        selected={p.chosen}
        onSelect={p.onChoose}
        columns={[
          { key: "m", head: "Metric", cell: (m) => metricName(m) },
          {
            key: "v",
            head: "This period",
            num: true,
            cell: (m) => <strong title={result.notes[m]}>{num(result.metrics[m])}</strong>,
          },
          { key: "b", head: "Reference", num: true, cell: (m) => num(baseline?.metrics[m]) },
          {
            key: "d",
            head: "Difference",
            num: true,
            cell: (m) => {
              const [a, b] = [result.metrics[m], baseline?.metrics[m]];
              if (a == null || b == null) return "n/a";
              return `${a >= b ? "+" : "−"}${num(Math.abs(a - b))}`;
            },
          },
          {
            key: "i",
            head: "95% interval",
            num: true,
            cell: (m) =>
              primary?.metric === m && primary.ci95
                ? `${num(primary.ci95[0])} to ${num(primary.ci95[1])}`
                : "",
          },
        ]}
      />
      {primary && (
        <p className="text-muted mt-7 max-w-[80ch]">
          {metricName(primary.metric)} is {pct(Math.abs(primary.degradation), 0)}{" "}
          {primary.degradation > 0 ? "worse" : "better"} than the reference.{" "}
          {primary.degradation > 0 &&
            (primary.outside_noise
              ? "The change is larger than sampling noise explains."
              : "The change is within sampling noise.")}
        </p>
      )}
    </Section>
  );
}

function Breakdown({ r }: { r: Evaluation }) {
  if (r.residuals)
    return (
      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Residuals" note="Actual minus predicted">
          <Histogram label="Residual distribution" {...r.residuals.histogram} height={260} />
          <p className="text-muted mt-3">
            Average residual {num(r.residuals.bias)}.{" "}
            {r.residuals.bias > 0 ? "Predictions run low." : "Predictions run high."}
          </p>
        </Section>
        <Section title="Residual by predicted value" note="Up to 400 evenly spaced rows">
          <ResidualScatter points={r.residuals.sample} />
        </Section>
      </div>
    );
  return (
    <>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        {r.confusion_matrix && <Confusion {...r.confusion_matrix} />}
        <Section title="By class">
          <Table
            label="Scores by class"
            rows={r.per_class ?? []}
            rowKey={(c) => c.label}
            columns={[
              { key: "l", head: "Class", cell: (c) => c.label },
              { key: "p", head: "Precision", num: true, cell: (c) => num(c.precision) },
              { key: "r", head: "Recall", num: true, cell: (c) => num(c.recall) },
              { key: "f", head: "F1", num: true, cell: (c) => num(c.f1) },
              { key: "s", head: "Rows", num: true, cell: (c) => int(c.support) },
            ]}
          />
        </Section>
      </div>
      {r.roc_curve && r.pr_curve && (
        <div className="grid gap-5 lg:grid-cols-2">
          <Section title="ROC curve" note={`Area ${num(r.metrics.roc_auc)}, dashed line is chance`}>
            <CurveChart
              label="ROC curve"
              points={r.roc_curve}
              x="False positive rate"
              y="True positive rate"
              chance="diagonal"
            />
          </Section>
          <Section
            title="Precision and recall"
            note={`Average precision ${num(r.average_precision)}, dashed line is chance`}
          >
            <CurveChart
              label="Precision-recall curve"
              points={r.pr_curve}
              x="Recall"
              y="Precision"
              chance={r.positive_rate}
            />
          </Section>
        </div>
      )}
    </>
  );
}

function Confusion({ labels, matrix }: { labels: string[]; matrix: number[][] }) {
  return (
    <Section title="Confusion matrix" note="Shading is the share of each actual class">
      <div className="overflow-x-auto">
        <table aria-label="Confusion matrix" className="border-separate border-spacing-0.5">
          <thead>
            <tr>
              <td />
              {labels.map((l) => (
                <th key={l} scope="col" className="text-muted px-3 pb-1 font-medium">
                  Predicted {l}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {matrix.map((row, i) => {
              const total = row.reduce((a, b) => a + b, 0) || 1;
              return (
                <tr key={labels[i]}>
                  <th scope="row" className="text-muted pr-3 text-left font-medium">
                    Actual {labels[i]}
                  </th>
                  {row.map((n, j) => (
                    <td
                      key={j}
                      className="min-w-28 px-4 py-3 text-center"
                      style={{
                        background: `color-mix(in oklab, var(--current) ${Math.round((n / total) * 45)}%, var(--surface))`,
                      }}
                    >
                      <span className="block text-base font-semibold">{int(n)}</span>
                      {pct(n / total, 0)}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Section>
  );
}
