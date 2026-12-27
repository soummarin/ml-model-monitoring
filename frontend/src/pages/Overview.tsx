import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";
import { api } from "../lib/api";
import { ago, int, metricName, num, pct } from "../lib/format";
import type { Alert, Overview as Data, Page } from "../lib/types";
import {
  Empty,
  HealthMark,
  Loaded,
  PageHeader,
  Section,
  SeverityMark,
  Table,
  type Column,
} from "../ui";
import { WindowStrip } from "../ui/WindowStrip";

function headline(o: Data): string {
  const { critical, warning, healthy } = o.health;
  if (critical + warning + healthy === 0) return "No active version has been evaluated yet.";
  const parts = [
    critical && `${critical} critical`,
    warning && `${warning} with warnings`,
    healthy && `${healthy} healthy`,
  ].filter(Boolean);
  return `Active versions: ${parts.join(", ")}.`;
}

type Row = Data["versions"][number];

export function Overview() {
  const go = useNavigate();
  const overview = useQuery({
    queryKey: ["overview"],
    queryFn: () => api.get<Data>("/overview"),
    refetchInterval: 30_000,
  });
  const alerts = useQuery({
    queryKey: ["alerts", "open"],
    queryFn: () => api.get<Page<Alert>>("/alerts", { status: "open", limit: 6 }),
    refetchInterval: 30_000,
  });
  const columns: Column<Row>[] = [
    {
      key: "v",
      head: "Version",
      cell: (v) => (
        <>
          <Link
            className="font-semibold underline-offset-4 hover:underline"
            to={`/models/${v.model_id}`}
          >
            {v.model} {v.version}
          </Link>
          <span className="text-muted block text-[13px]">
            {v.algorithm}
            {!v.active && ", deactivated"}
          </span>
        </>
      ),
    },
    {
      key: "h",
      head: "Windows, oldest first",
      cell: (v) =>
        v.history.length ? (
          <div className="w-56">
            <WindowStrip
              label={`Windows for ${v.model} ${v.version}`}
              cells={v.history.map((h) => ({
                id: h.run_id,
                start: h.window_start,
                end: h.window_end,
                health: h.health,
                note: `${h.finding_count} findings.`,
              }))}
              onSelect={(id) => void go(`/drift?v=${v.version_id}&run=${id}`)}
            />
          </div>
        ) : (
          <span className="text-muted">No runs</span>
        ),
    },
    {
      key: "s",
      head: "Latest",
      cell: (v) => <HealthMark health={v.history.at(-1)?.health ?? null} />,
    },
    {
      key: "m",
      head: "Last measured performance",
      cell: (v) => {
        const p = v.history.findLast((h) => h.primary)?.primary;
        if (!p) return <span className="text-muted">Waiting for labels</span>;
        return (
          <>
            {metricName(p.metric)} {num(p.value)}
            <span className="text-muted block text-[13px]">reference {num(p.baseline)}</span>
          </>
        );
      },
    },
    {
      key: "d",
      head: "Drifted features",
      num: true,
      cell: (v) => {
        const h = v.history.at(-1);
        return h?.drifted == null ? "n/a" : `${h.drifted} (${pct(h.drift_share, 0)})`;
      },
    },
    {
      key: "a",
      head: "Anomaly rate",
      num: true,
      cell: (v) => pct(v.history.at(-1)?.anomaly_rate),
    },
    {
      key: "l",
      head: "Last prediction",
      num: true,
      cell: (v) => <span className="whitespace-nowrap">{ago(v.last_prediction_at)}</span>,
    },
  ];
  return (
    <>
      <PageHeader
        title="Overview"
        intro={
          overview.data &&
          `${headline(overview.data)} ${int(overview.data.predictions_24h)} predictions in the last 24 hours.`
        }
      />
      <div className="space-y-5">
        <Section
          title="Model versions"
          note="Each bar is one monitoring window. Taller means more severe."
        >
          <Loaded query={overview} rows={6}>
            {(o) =>
              o.versions.length === 0 ? (
                <Empty title="No models registered">
                  Start in the{" "}
                  <Link className="underline" to="/models">
                    model registry
                  </Link>
                  , or load the demo with <code>modelpulse demo</code>.
                </Empty>
              ) : (
                <Table
                  label="Model versions"
                  rows={o.versions}
                  rowKey={(v) => v.version_id}
                  columns={columns}
                />
              )
            }
          </Loaded>
        </Section>
        <Section
          title="Open alerts"
          actions={
            <Link className="underline underline-offset-4" to="/alerts">
              See all alerts
            </Link>
          }
        >
          <Loaded query={alerts}>
            {(a) =>
              a.items.length === 0 ? (
                <Empty title="No open alerts" />
              ) : (
                <ul className="divide-line -my-4 divide-y">
                  {a.items.map((x) => (
                    <li
                      key={x.id}
                      className="grid gap-x-6 gap-y-0.5 py-2.5 sm:grid-cols-[6rem_13rem_1fr_auto]"
                    >
                      <SeverityMark severity={x.severity} />
                      <Link
                        className="font-medium underline-offset-4 hover:underline"
                        to={`/alerts?id=${x.id}`}
                      >
                        {x.model_name} {x.version}
                      </Link>
                      <span>{x.message}</span>
                      <span className="text-muted">{ago(x.last_seen_at)}</span>
                    </li>
                  ))}
                </ul>
              )
            }
          </Loaded>
        </Section>
      </div>
    </>
  );
}
