import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { ContributionBars } from "../charts";
import { api } from "../lib/api";
import { dateTime, int, num, pct, show } from "../lib/format";
import { useParamsState, type Picked } from "../lib/hooks";
import type { Importance, LocalExplanation, Page, Prediction } from "../lib/types";
import { Button, Empty, Facts, Loaded, Section } from "../ui";
import { VersionScope } from "../ui/VersionScope";

const TOP = 12;

export function Explain() {
  return (
    <VersionScope
      title="Explainability"
      intro="SHAP values computed from the stored model file. They describe how this model uses its inputs, not what causes the outcome."
    >
      {(x) => (
        <>
          <Global picked={x} />
          <Local picked={x} />
        </>
      )}
    </VersionScope>
  );
}

const Unavailable = ({ x }: { x: { status: string; reason: string } }) => (
  <Empty
    title={x.status === "unsupported" ? "This model cannot be explained" : "No model file uploaded"}
  >
    {x.reason}
  </Empty>
);

function Global({ picked }: { picked: Picked }) {
  const [all, setAll] = useState(false);
  const q = useQuery({
    queryKey: ["importance", picked.version.id],
    queryFn: () => api.get<Importance>(`/versions/${picked.version.id}/importance`),
    staleTime: Infinity,
  });
  return (
    <Section
      title="What drives the model overall"
      note={
        q.data?.status === "available" &&
        `Mean absolute SHAP value over ${int(q.data.rows)} reference rows, in ${q.data.output} units`
      }
    >
      <Loaded query={q} rows={8}>
        {(d) => {
          if (d.status !== "available") return <Unavailable x={d} />;
          const max = d.features[0]?.importance || 1;
          return (
            <>
              <ol className="space-y-1.5">
                {d.features.slice(0, all ? undefined : TOP).map((f) => (
                  <li
                    key={f.feature}
                    className="grid grid-cols-[minmax(7rem,16rem)_1fr_3.5rem_3rem] items-center gap-3"
                  >
                    <span className="truncate">{f.feature}</span>
                    <span
                      className="block h-3.5"
                      style={{
                        width: `${(f.importance / max) * 100}%`,
                        background: "var(--current)",
                      }}
                    />
                    <span className="text-right">{num(f.importance)}</span>
                    <span className="text-muted text-right">{pct(f.share, 0)}</span>
                  </li>
                ))}
              </ol>
              {d.features.length > TOP && (
                <Button className="mt-4" onClick={() => setAll(!all)}>
                  {all ? `Show the top ${TOP}` : `Show all ${d.features.length} features`}
                </Button>
              )}
            </>
          );
        }}
      </Loaded>
    </Section>
  );
}

function Local({ picked }: { picked: Picked }) {
  const [params, set] = useParamsState();
  const recent = useQuery({
    queryKey: ["predictions", picked.version.id, "recent"],
    queryFn: () =>
      api.get<Page<Prediction>>(`/versions/${picked.version.id}/predictions`, { limit: 8 }),
  });
  const newest = recent.data?.items[0];
  const id = params.get("p") ?? (newest ? String(newest.id) : undefined);
  const one = useQuery({
    queryKey: ["prediction", id],
    queryFn: () => api.get<Prediction>(`/predictions/${id}`),
    enabled: !!id,
  });
  const why = useQuery({
    queryKey: ["explanation", id],
    queryFn: () => api.get<LocalExplanation>(`/predictions/${id}/explanation`),
    enabled: !!id,
    staleTime: Infinity,
  });
  return (
    <Section
      title="Why one prediction came out this way"
      actions={
        <Link className="underline underline-offset-4" to={`/predictions?v=${picked.version.id}`}>
          Find another prediction
        </Link>
      }
    >
      {recent.data?.total === 0 ? (
        <Empty title="No predictions recorded for this version" />
      ) : (
        <Loaded query={why} rows={8}>
          {(d) => {
            if (d.status !== "available") return <Unavailable x={d} />;
            const p = one.data;
            return (
              <div className="grid gap-x-12 gap-y-6 lg:grid-cols-[17rem_1fr]">
                <div className="space-y-5">
                  <Facts
                    items={[
                      ["Prediction", p?.prediction_id],
                      ["Time", p && dateTime(p.occurred_at)],
                      ["Predicted", p && show(p.predicted)],
                      ["Actual", p && (p.actual == null ? "Unknown" : show(p.actual))],
                      ["Average output", num(d.base_value)],
                      ["This output", num(d.model_output)],
                    ]}
                  />
                  {!d.matches_recorded_prediction && (
                    <p role="alert" className="border-warning border-l-4 pl-3">
                      The stored model file predicts {show(d.artifact_prediction)} for this row,
                      which differs from the recorded prediction. Production may be running a
                      different file.
                    </p>
                  )}
                  <div>
                    <p className="text-muted mb-1">Recent predictions</p>
                    <ul>
                      {recent.data?.items.map((r) => (
                        <li key={r.id}>
                          <button
                            type="button"
                            className="py-0.5 underline-offset-4 hover:underline aria-pressed:font-semibold"
                            aria-pressed={String(r.id) === id}
                            onClick={() => set({ p: String(r.id) })}
                          >
                            {r.prediction_id}, {show(r.predicted)}
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
                <div className="min-w-0">
                  <p className="mb-3 max-w-[68ch]">
                    {d.explained_class
                      ? `Blue pushes toward "${d.explained_class}", orange pushes away. `
                      : "Blue raises the prediction, orange lowers it. "}
                    <span className="text-muted">
                      Units are {d.output}. All contributions plus the average equal this output.
                    </span>
                  </p>
                  <ContributionBars rows={d.contributions} />
                </div>
              </div>
            );
          }}
        </Loaded>
      )}
    </Section>
  );
}
