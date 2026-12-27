import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api } from "../lib/api";
import { dateTime, int, pct, show } from "../lib/format";
import { useParamsState } from "../lib/hooks";
import type { Anomaly, Page, Run } from "../lib/types";
import { Empty, Loaded, Pager, Section, Select, Table } from "../ui";
import { RunMonitoring, RunPicker, VersionScope } from "../ui/VersionScope";

const LIMIT = 25;
const RULES: Record<string, string> = {
  out_of_range: "Value outside the reference range",
  unseen_category: "Unknown category",
  unexpected_missing: "Unexpected missing value",
  isolation_forest: "Unusual combination of values",
  unusual_prediction: "Unusual prediction",
  low_confidence: "Low confidence",
};
const ranked = (r: Record<string, number>) => Object.entries(r).sort((a, b) => b[1] - a[1]);

export function Anomalies() {
  return (
    <VersionScope
      title="Anomalies"
      intro="Individual predictions that look unlike the reference data. Each one lists why it was flagged."
      actions={(x) => <RunMonitoring picked={x} />}
    >
      {(x) => (
        <RunPicker picked={x}>{(run) => <View run={run} versionId={x.version.id} />}</RunPicker>
      )}
    </VersionScope>
  );
}

function View({ run, versionId }: { run: Run; versionId: string }) {
  const [params, set] = useParamsState();
  const s = run.anomaly_summary;
  const wanted = params.get("rule") ?? "";
  const rule = s && wanted in s.by_rule ? wanted : "";
  const offset = Number(params.get("offset") ?? 0);
  const q = useQuery({
    queryKey: ["anomalies", run.id, rule, offset],
    queryFn: () =>
      api.get<Page<Anomaly>>(`/runs/${run.id}/anomalies`, { rule, offset, limit: LIMIT }),
    placeholderData: keepPreviousData,
  });
  if (!s || s.rate == null)
    return <Empty title="Nothing to evaluate">This window has no predictions.</Empty>;
  return (
    <>
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Section
          title="Reasons"
          note={`${int(s.count)} of ${int(s.evaluated)} predictions flagged, ${pct(s.rate)}`}
        >
          {s.count === 0 ? (
            <Empty title="No anomalies in this window" />
          ) : (
            <Table
              label="Reasons"
              rows={ranked(s.by_rule)}
              rowKey={([k]) => k}
              selected={rule}
              onSelect={([k]) => set({ rule: k === rule ? null : k, offset: null })}
              columns={[
                { key: "r", head: "Reason", cell: ([k]) => RULES[k] ?? k },
                { key: "n", head: "Predictions", num: true, cell: ([, n]) => int(n) },
              ]}
            />
          )}
        </Section>
        <Section title="Features involved" note="From checks on single features">
          {Object.keys(s.by_feature).length === 0 ? (
            <Empty title="No single feature stands out" />
          ) : (
            <Table
              label="Features involved"
              rows={ranked(s.by_feature).slice(0, 8)}
              rowKey={([k]) => k}
              columns={[
                { key: "f", head: "Feature", cell: ([k]) => k },
                { key: "n", head: "Predictions", num: true, cell: ([, n]) => int(n) },
              ]}
            />
          )}
        </Section>
      </div>
      {s.count > 0 && (
        <Section
          title="Flagged predictions"
          note={
            s.stored < s.count
              ? `The ${int(s.stored)} with the most reasons are stored`
              : "Most reasons first"
          }
          actions={
            <Select
              label="Filter by reason"
              hideLabel
              value={rule}
              onChange={(e) => set({ rule: e.target.value, offset: null })}
              options={[
                { value: "", label: "All reasons" },
                ...ranked(s.by_rule).map(([k]) => ({ value: k, label: RULES[k] ?? k })),
              ]}
            />
          }
        >
          <Loaded query={q} rows={8}>
            {(d) => (
              <>
                <Table
                  inset
                  label="Flagged predictions"
                  rows={d.items}
                  rowKey={(a) => a.id}
                  columns={[
                    {
                      key: "i",
                      head: "Prediction",
                      cell: (a) => (
                        <Link
                          className="font-medium whitespace-nowrap underline underline-offset-4"
                          to={`/explain?v=${versionId}&p=${a.prediction.id}`}
                        >
                          {a.prediction.prediction_id}
                        </Link>
                      ),
                    },
                    {
                      key: "t",
                      head: "Time",
                      cell: (a) => (
                        <span className="whitespace-nowrap">
                          {dateTime(a.prediction.occurred_at)}
                        </span>
                      ),
                    },
                    { key: "p", head: "Predicted", cell: (a) => show(a.prediction.predicted) },
                    {
                      key: "r",
                      head: "Why it was flagged",
                      cell: (a) => (
                        <ul>
                          {a.reasons.map((r, i) => (
                            <li key={i}>{r.message}</li>
                          ))}
                        </ul>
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
            )}
          </Loaded>
        </Section>
      )}
    </>
  );
}
