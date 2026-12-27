import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../lib/api";
import {
  dateTime,
  EFFECTS,
  int,
  metricName,
  num,
  orderedMetrics,
  pct,
  pValue,
  TESTS,
  windowLabel,
} from "../lib/format";
import { useParamsState } from "../lib/hooks";
import type { Page, Report } from "../lib/types";
import { Button, Empty, HealthMark, Loaded, PageHeader, Section, SeverityMark, Table } from "../ui";
import { VerdictMark } from "../ui/Verdict";

export function Reports() {
  const [params, set] = useParamsState();
  const q = useQuery({
    queryKey: ["reports"],
    queryFn: () => api.get<Page<Report>>("/reports", { limit: 100 }),
  });
  const report = q.data?.items.find((r) => r.id === params.get("id")) ?? q.data?.items[0];
  return (
    <>
      <PageHeader
        title="Reports"
        intro="A fixed record of one monitoring run. Every number is copied from the stored result."
      />
      <Loaded query={q} rows={8}>
        {(d) =>
          !report ? (
            <Empty title="No reports yet">
              Open a run under{" "}
              <Link className="underline" to="/drift">
                Data drift
              </Link>{" "}
              and choose Create report.
            </Empty>
          ) : (
            <div className="grid items-start gap-5 xl:grid-cols-[22rem_1fr]">
              <Section title="All reports">
                <ul className="-mx-4 -my-4">
                  {d.items.map((r) => (
                    <li key={r.id} className="border-line border-b last:border-0">
                      <button
                        type="button"
                        aria-pressed={r.id === report.id}
                        onClick={() => set({ id: r.id })}
                        className="hover:bg-hover aria-pressed:bg-hover w-full px-4 py-2.5 text-left"
                      >
                        <span className="flex justify-between gap-3 font-medium">
                          {r.content.model.name} {r.content.version.version}
                          <HealthMark health={r.content.health} />
                        </span>
                        <span className="text-muted text-[13px]">
                          {windowLabel(r.content.window.start, r.content.window.end)}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </Section>
              <View r={report} />
            </div>
          )
        }
      </Loaded>
    </>
  );
}

async function download(r: Report) {
  const text = await api.text(`/reports/${r.id}/markdown`);
  const href = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
  const a = document.createElement("a");
  a.href = href;
  a.download = `${r.content.model.name}-${r.content.version.version}-${r.content.window.end.slice(0, 10)}.md`;
  a.click();
  URL.revokeObjectURL(href);
}

const Part = ({ title, children }: { title: string; children: ReactNode }) => (
  <section>
    <h3 className="mb-2 font-semibold">{title}</h3>
    {children}
  </section>
);

function View({ r }: { r: Report }) {
  const c = r.content;
  const base = c.performance.baseline?.metrics ?? {};
  const compared = c.version_comparison.find((v) => v.metrics)?.metrics ?? {};
  return (
    <article className="bg-surface border-line min-w-0 space-y-8 border p-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-xl">
            {c.model.name} {c.version.version}
          </h2>
          <p>{windowLabel(c.window.start, c.window.end)}</p>
          <p className="text-muted">
            Created {dateTime(r.created_at)} by {r.created_by}
          </p>
        </div>
        <Button onClick={() => void download(r)}>Download Markdown</Button>
      </header>
      <Part title="Status">
        <HealthMark health={c.health} />
        <p className="mt-1">
          {int(c.predictions)} predictions, {int(c.labeled)} with ground truth.
        </p>
        <ul className="mt-3 space-y-1.5">
          {c.findings.length === 0 && <li>No enabled check was violated.</li>}
          {c.findings.map((f) => (
            <li key={f.kind} className="grid gap-x-4 sm:grid-cols-[6rem_1fr]">
              <SeverityMark severity={f.severity} />
              {f.message}
            </li>
          ))}
        </ul>
      </Part>
      <Part title="Suggested investigation">
        <ol className="max-w-[80ch] list-decimal space-y-1.5 pl-5">
          {c.suggestions.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ol>
      </Part>
      <Part title="Performance">
        {c.performance.metrics ? (
          <Table
            inset
            label="Performance"
            rows={orderedMetrics(c.performance.metrics)}
            rowKey={(m) => m}
            columns={[
              { key: "m", head: "Metric", cell: metricName },
              {
                key: "v",
                head: "This window",
                num: true,
                cell: (m) => num(c.performance.metrics![m]),
              },
              { key: "b", head: "Reference", num: true, cell: (m) => num(base[m]) },
            ]}
          />
        ) : (
          <p>{c.performance.reason}</p>
        )}
      </Part>
      <Part title={`Features, ${c.data_drift.drifted} of ${c.data_drift.evaluated} drifted`}>
        <Table
          inset
          label="Features"
          rows={c.features}
          rowKey={(f) => f.feature}
          columns={[
            { key: "f", head: "Feature", cell: (f) => f.feature },
            { key: "v", head: "Verdict", cell: (f) => <VerdictMark verdict={f.verdict} /> },
            { key: "t", head: "Test", cell: (f) => (f.test ? TESTS[f.test] : "n/a") },
            {
              key: "e",
              head: "Effect",
              num: true,
              cell: (f) => (f.effect_metric ? `${EFFECTS[f.effect_metric]} ${num(f.effect)}` : ""),
            },
            { key: "p", head: "Adjusted p", num: true, cell: (f) => pValue(f.p_adjusted) },
            { key: "m", head: "Missing", num: true, cell: (f) => pct(f.missing_current) },
          ]}
        />
      </Part>
      <Part title="Anomalies">
        <p>
          {int(c.anomalies.count)} predictions flagged, {pct(c.anomalies.rate)}.
        </p>
        <ul className="mt-2 space-y-1">
          {c.anomalies.examples.map((e) => (
            <li key={e.prediction_id}>
              <span className="font-medium">{e.prediction_id}</span>{" "}
              <span className="text-muted">{e.reasons.join(" ")}</span>
            </li>
          ))}
        </ul>
      </Part>
      {c.version_comparison.length > 1 && (
        <Part title="Versions over the same window">
          <Table
            inset
            label="Versions"
            rows={c.version_comparison}
            rowKey={(v) => v.version}
            columns={[
              { key: "v", head: "Version", cell: (v) => v.version },
              { key: "h", head: "Status", cell: (v) => <HealthMark health={v.health} /> },
              ...orderedMetrics(compared).map((m) => ({
                key: m,
                head: metricName(m),
                num: true,
                cell: (v: (typeof c.version_comparison)[number]) => num(v.metrics?.[m]),
              })),
              { key: "d", head: "Drift share", num: true, cell: (v) => pct(v.drift_share) },
              { key: "l", head: "p95, ms", num: true, cell: (v) => num(v.latency_p95) },
            ]}
          />
        </Part>
      )}
    </article>
  );
}
