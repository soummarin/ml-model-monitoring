import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "../lib/api";
import { ago, dateTime, words } from "../lib/format";
import { useAction, useParamsState, useUser } from "../lib/hooks";
import type { Alert, AlertDetail, Page } from "../lib/types";
import {
  Button,
  Empty,
  ErrorNote,
  Facts,
  Field,
  Loaded,
  PageHeader,
  Pager,
  Section,
  Select,
  SeverityMark,
  Table,
} from "../ui";

const LIMIT = 25;
const FILTERS = {
  status: ["open", "acknowledged", "resolved"],
  severity: ["critical", "warning"],
  kind: [
    "performance_degradation",
    "data_drift",
    "prediction_drift",
    "anomaly_frequency",
    "missing_data",
    "ingestion_failures",
  ],
};
const LABELS = { status: "Status", severity: "Severity", kind: "Condition" };

export function Alerts() {
  const [params, set] = useParamsState();
  const keys = Object.keys(FILTERS) as (keyof typeof FILTERS)[];
  const filter = Object.fromEntries(keys.map((k) => [k, params.get(k) ?? ""]));
  const offset = Number(params.get("offset") ?? 0);
  const q = useQuery({
    queryKey: ["alerts", "list", filter, offset],
    queryFn: () => api.get<Page<Alert>>("/alerts", { ...filter, offset, limit: LIMIT }),
    placeholderData: keepPreviousData,
  });
  const id = params.get("id") ?? q.data?.items[0]?.id;
  return (
    <>
      <PageHeader
        title="Alerts"
        intro="One alert per version and condition. Repeats are counted on the live alert instead of creating new ones."
      />
      <div className="space-y-5">
        <div className="grid gap-3 sm:grid-cols-3 lg:max-w-3xl">
          {keys.map((k) => (
            <Select
              key={k}
              label={LABELS[k]}
              value={filter[k]}
              onChange={(e) => set({ [k]: e.target.value, id: null, offset: null })}
              options={[
                { value: "", label: "Any" },
                ...FILTERS[k].map((v) => ({ value: v, label: words(v) })),
              ]}
            />
          ))}
        </div>
        <div className="grid items-start gap-5 xl:grid-cols-[3fr_2fr]">
          <Section title="Alerts" note={q.data && `${q.data.total} match`}>
            <Loaded query={q} rows={8}>
              {(d) =>
                d.items.length === 0 ? (
                  <Empty title="No alerts match">
                    Alerts appear when a monitoring run violates an enabled rule.
                  </Empty>
                ) : (
                  <>
                    <Table
                      label="Alerts"
                      rows={d.items}
                      rowKey={(a) => a.id}
                      selected={id}
                      onSelect={(a) => set({ id: a.id })}
                      columns={[
                        { key: "k", head: "Condition", cell: (a) => words(a.kind) },
                        { key: "v", head: "Version", cell: (a) => `${a.model_name} ${a.version}` },
                        {
                          key: "s",
                          head: "Severity",
                          cell: (a) => <SeverityMark severity={a.severity} />,
                        },
                        { key: "t", head: "Status", cell: (a) => words(a.status) },
                        { key: "n", head: "Times", num: true, cell: (a) => a.occurrences },
                        {
                          key: "l",
                          head: "Last seen",
                          num: true,
                          cell: (a) => (
                            <span className="whitespace-nowrap">{ago(a.last_seen_at)}</span>
                          ),
                        },
                      ]}
                    />
                    <Pager
                      total={d.total}
                      offset={offset}
                      limit={LIMIT}
                      onChange={(o) => set({ offset: o ? String(o) : null })}
                    />
                  </>
                )
              }
            </Loaded>
          </Section>
          {id && <Detail key={id} id={id} />}
        </div>
      </div>
    </>
  );
}

function Detail({ id }: { id: string }) {
  const { canEdit } = useUser();
  const [note, setNote] = useState("");
  const q = useQuery({
    queryKey: ["alert", id],
    queryFn: () => api.get<AlertDetail>(`/alerts/${id}`),
  });
  const act = useAction(
    (action: "acknowledge" | "resolve") =>
      api.post<AlertDetail>(`/alerts/${id}/${action}`, { note }),
    [["alert", id], ["alerts"], ["overview"]],
  );
  const send = (action: "acknowledge" | "resolve") =>
    act.mutate(action, { onSuccess: () => setNote("") });
  return (
    <Section title={q.data ? words(q.data.kind) : "Alert"}>
      <Loaded query={q} rows={6}>
        {(a) => (
          <div className="space-y-5">
            <p className="text-base">{a.message}</p>
            <Facts
              items={[
                ["Version", `${a.model_name} ${a.version}`],
                ["Severity", <SeverityMark key="s" severity={a.severity} />],
                ["Status", words(a.status)],
                ["Alert limit", String(a.evidence.threshold ?? "n/a")],
                ["First seen", dateTime(a.created_at)],
                ["Last seen", dateTime(a.last_seen_at)],
              ]}
            />
            {a.run_id && (
              <Link
                className="inline-block underline underline-offset-4"
                to={`/${a.kind === "anomaly_frequency" ? "anomalies" : "drift"}?v=${a.version_id}&run=${a.run_id}`}
              >
                Open the monitoring run
              </Link>
            )}
            {canEdit && a.status !== "resolved" && (
              <div className="border-line space-y-3 border-t pt-4">
                <Field
                  label="Note"
                  value={note}
                  maxLength={2000}
                  onChange={(e) => setNote(e.target.value)}
                />
                <ErrorNote error={act.error} />
                <div className="flex gap-2">
                  {a.status === "open" && (
                    <Button
                      variant="primary"
                      disabled={act.isPending}
                      onClick={() => send("acknowledge")}
                    >
                      Acknowledge
                    </Button>
                  )}
                  <Button disabled={act.isPending} onClick={() => send("resolve")}>
                    Resolve
                  </Button>
                </div>
              </div>
            )}
            <div>
              <h3 className="mb-2 font-semibold">History</h3>
              <ol className="border-line space-y-2.5 border-l pl-4">
                {[...a.events].reverse().map((e, i) => (
                  <li key={i}>
                    <span className="font-medium">{words(e.event)}</span> by {e.actor}
                    <span className="text-muted">, {dateTime(e.created_at)}</span>
                    {e.note && <p className="text-muted">{e.note}</p>}
                  </li>
                ))}
              </ol>
            </div>
          </div>
        )}
      </Loaded>
    </Section>
  );
}
