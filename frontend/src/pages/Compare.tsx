import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { OverlapHistogram, PairedBars } from "../charts";
import { api } from "../lib/api";
import { int, metricName, num, orderedMetrics, pct } from "../lib/format";
import { useModels, useParamsState } from "../lib/hooks";
import type { Comparison, CompareSide, Model } from "../lib/types";
import { Empty, Loaded, PageHeader, Section, Select, Table } from "../ui";

const COLORS: [string, string] = ["var(--current)", "var(--other)"];

export function Compare() {
  const models = useModels();
  const [params, set] = useParamsState();
  const eligible = (models.data ?? []).filter((m) => m.versions.length > 1);
  const model = eligible.find((m) => m.id === params.get("model")) ?? eligible[0];
  return (
    <>
      <PageHeader
        title="Compare versions"
        intro="Two versions of one model over the same period. Differences are shown as measured, without a ranking."
        actions={
          model && (
            <Select
              label="Model"
              hideLabel
              value={model.id}
              onChange={(e) => set({ model: e.target.value, a: null, b: null })}
              options={eligible.map((m) => ({ value: m.id, label: m.name }))}
            />
          )
        }
      />
      <Loaded query={models}>
        {() =>
          model ? (
            <View key={model.id} model={model} />
          ) : (
            <Empty title="Nothing to compare yet">
              Register at least two versions of the same model.
            </Empty>
          )
        }
      </Loaded>
    </>
  );
}

function View({ model }: { model: Model }) {
  const [params, set] = useParamsState();
  const a = params.get("a") ?? model.versions.at(-2)!.id;
  const b = params.get("b") ?? model.versions.at(-1)!.id;
  const days = params.get("days") ?? "90";
  const [now] = useState(() => Date.now());
  const q = useQuery({
    queryKey: ["compare", a, b, days, now],
    enabled: a !== b,
    queryFn: () =>
      api.get<Comparison>("/compare", {
        a,
        b,
        start: new Date(now - Number(days) * 86400_000).toISOString(),
        end: new Date(now).toISOString(),
      }),
    placeholderData: keepPreviousData,
  });
  const options = model.versions.map((v) => ({
    value: v.id,
    label: `${v.version}, ${v.algorithm}`,
  }));
  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-3 lg:max-w-4xl">
        <Select
          label="Version A"
          value={a}
          options={options}
          onChange={(e) => set({ a: e.target.value })}
        />
        <Select
          label="Version B"
          value={b}
          options={options}
          onChange={(e) => set({ b: e.target.value })}
        />
        <Select
          label="Period"
          value={days}
          onChange={(e) => set({ days: e.target.value })}
          options={["1", "7", "30", "90"].map((n) => ({
            value: n,
            label: n === "1" ? "Last 24 hours" : `Last ${n} days`,
          }))}
        />
      </div>
      {a === b ? (
        <Empty title="Choose two different versions" />
      ) : (
        <Loaded query={q} rows={10}>
          {(d) => <Result d={d} />}
        </Loaded>
      )}
    </div>
  );
}

interface Measure {
  name: string;
  cell: (s: CompareSide) => ReactNode;
  raw?: (s: CompareSide) => number | null | undefined;
}

function measures({ a, b }: Comparison): Measure[] {
  const plain = (name: string, raw: NonNullable<Measure["raw"]>): Measure => ({
    name,
    raw,
    cell: (s) => num(raw(s)),
  });
  return [
    { name: "Predictions", cell: (s) => int(s.predictions) },
    { name: "With ground truth", cell: (s) => int(s.labeled) },
    ...orderedMetrics(a.metrics ?? b.metrics ?? {}).map((m) =>
      plain(metricName(m), (s) => s.metrics?.[m]),
    ),
    plain("Median latency, ms", (s) => s.latency?.p50),
    plain("95th percentile latency, ms", (s) => s.latency?.p95),
    { name: "Drifted features, latest run", cell: (s) => pct(s.drift?.share) },
    { name: "Prediction drift, latest run", cell: (s) => num(s.drift?.prediction_effect) },
    { name: "Anomaly rate, latest run", cell: (s) => pct(s.drift?.anomaly_rate) },
  ];
}

function importanceRows({ a, b }: Comparison) {
  if (a.importance.status !== "available" || b.importance.status !== "available") return [];
  const share = new Map(b.importance.features.map((f) => [f.feature, f.share]));
  return a.importance.features
    .map((f) => ({ name: f.feature, a: f.share, b: share.get(f.feature) ?? 0 }))
    .sort((x, y) => y.a + y.b - x.a - x.b)
    .slice(0, 10);
}

function Result({ d }: { d: Comparison }) {
  const { a, b, paired, prediction_distribution: dist } = d;
  const importance = importanceRows(d);
  const names: [string, string] = [a.version, b.version];
  return (
    <>
      <Section title="On the same requests">
        {paired ? (
          <p className="max-w-[80ch] text-base">
            Across {int(paired.rows)} requests scored by both, {metricName(paired.metric)} is{" "}
            <strong>{num(paired.a)}</strong> for {a.version} and <strong>{num(paired.b)}</strong>{" "}
            for {b.version}. The difference is {num(paired.difference)}, with a 95% interval of{" "}
            {num(paired.ci95[0])} to {num(paired.ci95[1])}.{" "}
            {paired.conclusive
              ? "The interval excludes zero."
              : "The interval includes zero, so this data does not separate them."}
            {paired.agreement != null &&
              ` The two agree on ${pct(paired.agreement)} of the requests.`}
          </p>
        ) : (
          <Empty title="No shared labeled requests">
            The versions scored different traffic, so the differences below may come from the
            traffic and not the models.
          </Empty>
        )}
      </Section>
      <Section title="Measurements">
        <Table
          label="Measurements"
          rows={measures(d)}
          rowKey={(r) => r.name}
          columns={[
            { key: "n", head: "Measure", cell: (r) => r.name },
            { key: "a", head: a.version, num: true, cell: (r) => r.cell(a) },
            { key: "b", head: b.version, num: true, cell: (r) => r.cell(b) },
            {
              key: "d",
              head: `Difference, ${b.version} minus ${a.version}`,
              num: true,
              cell: (r) => {
                const [x, y] = [r.raw?.(a), r.raw?.(b)];
                if (x == null || y == null) return "";
                return `${y >= x ? "+" : "−"}${num(Math.abs(y - x))}`;
              },
            },
          ]}
        />
      </Section>
      <div className="grid items-start gap-5 xl:grid-cols-2">
        <Section title="Prediction distribution">
          {!dist ? (
            <Empty title="Both versions need predictions in this period" />
          ) : dist.kind === "numeric" ? (
            <OverlapHistogram
              label="Prediction distribution by version"
              edges={dist.edges}
              base={dist.b}
              over={dist.a}
              names={[b.version, a.version]}
              colors={[COLORS[1], COLORS[0]]}
              height={280}
            />
          ) : (
            <PairedBars
              label="Predicted class shares by version"
              names={names}
              colors={COLORS}
              rows={dist.labels.map((l, i) => ({ name: l, a: dist.a[i]!, b: dist.b[i]! }))}
            />
          )}
        </Section>
        <Section title="Feature importance" note="Share of total mean absolute SHAP value">
          {importance.length ? (
            <PairedBars
              label="Feature importance by version"
              names={names}
              colors={COLORS}
              rows={importance}
            />
          ) : (
            <Empty title="Both versions need an explainable model file" />
          )}
        </Section>
      </div>
    </>
  );
}
