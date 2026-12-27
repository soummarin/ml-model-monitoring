import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../lib/api";
import { int, windowLabel } from "../lib/format";
import {
  useAction,
  useParamsState,
  useRuns,
  useSelectedVersion,
  useUser,
  type Picked,
} from "../lib/hooks";
import type { Run } from "../lib/types";
import { Button, Dialog, Empty, ErrorNote, Field, HealthMark, Loaded, PageHeader, Select } from ".";
import { WindowStrip } from "./WindowStrip";

/** Header, version picker and empty state shared by every page about one version. */
export function VersionScope(p: {
  title: string;
  intro: string;
  actions?: (x: Picked) => ReactNode;
  children: (x: Picked) => ReactNode;
}) {
  const { models, picked } = useSelectedVersion();
  const [, set] = useParamsState();
  return (
    <>
      <PageHeader
        title={p.title}
        intro={p.intro}
        actions={
          picked && (
            <>
              <Select
                label="Model version"
                hideLabel
                value={picked.version.id}
                // A run or prediction of the old version means nothing for the new one.
                onChange={(e) =>
                  set({ v: e.target.value, run: null, p: null, offset: null, feature: null })
                }
                options={(models.data ?? []).flatMap((m) =>
                  m.versions.map((v) => ({ value: v.id, label: `${m.name} ${v.version}` })),
                )}
              />
              {p.actions?.(picked)}
            </>
          )
        }
      />
      <Loaded query={models}>
        {() =>
          picked ? (
            <div key={picked.version.id} className="space-y-5">
              {p.children(picked)}
            </div>
          ) : (
            <Empty title="No model versions yet">
              Register a model and add a version in the{" "}
              <Link className="underline" to="/models">
                model registry
              </Link>
              .
            </Empty>
          )
        }
      </Loaded>
    </>
  );
}

export function RunMonitoring({ picked }: { picked: Picked }) {
  const { canEdit } = useUser();
  const [open, setOpen] = useState(false);
  const [end, setEnd] = useState("");
  const [length, setLength] = useState(String(picked.model.config.window_hours));
  const run = useAction(async () => {
    const stop = end ? new Date(end) : new Date();
    const start = new Date(stop.getTime() - Number(length) * 3600_000);
    return api.post<Run>(`/versions/${picked.version.id}/runs`, {
      window_start: start.toISOString(),
      window_end: stop.toISOString(),
    });
  }, [["runs", picked.version.id], ["overview"]]);
  if (!canEdit) return null;
  return (
    <>
      <Button variant="primary" onClick={() => setOpen(true)}>
        Run monitoring
      </Button>
      <Dialog title="Run monitoring" open={open} onClose={() => setOpen(false)}>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            run.mutate(undefined, { onSuccess: () => setOpen(false) });
          }}
        >
          <Field
            label="Window length in hours"
            type="number"
            min={0.1}
            max={8784}
            step="any"
            required
            value={length}
            onChange={(e) => setLength(e.target.value)}
          />
          <Field
            label="Window end"
            type="datetime-local"
            value={end}
            onChange={(e) => setEnd(e.target.value)}
            hint="Leave empty to end now."
          />
          <ErrorNote error={run.error} />
          <Button type="submit" variant="primary" busy={run.isPending}>
            Start run
          </Button>
        </form>
      </Dialog>
    </>
  );
}

/** Lets the reader choose a finished run on the strip, then renders its details. */
export function RunPicker(p: { picked: Picked; children: (run: Run) => ReactNode }) {
  const runs = useRuns(p.picked.version.id);
  const [params, set] = useParamsState();
  return (
    <Loaded query={runs}>
      {({ items }) => {
        const done = items.filter((r) => r.status === "succeeded");
        const waiting = items.filter((r) => r.status === "queued" || r.status === "running").length;
        const run = done.find((r) => r.id === params.get("run")) ?? done[0];
        return (
          <>
            {waiting > 0 && (
              <p role="status" className="border-ink bg-surface border-l-4 px-3 py-2.5">
                {waiting} monitoring {waiting === 1 ? "run is" : "runs are"} in progress. Results
                appear here when {waiting === 1 ? "it finishes" : "they finish"}.
              </p>
            )}
            {items[0]?.status === "failed" && (
              <ErrorNote error={new Error(`The latest run failed. ${items[0].error}`)} />
            )}
            {run ? (
              <>
                <div className="bg-surface border-line grid items-end gap-x-8 gap-y-4 border p-4 md:grid-cols-[minmax(0,1fr)_auto]">
                  <WindowStrip
                    tall
                    label="Monitoring windows, oldest first"
                    selected={run.id}
                    onSelect={(id) => set({ run: id, offset: null, p: null })}
                    cells={[...done].reverse().map((r) => ({
                      id: r.id,
                      start: r.window_start,
                      end: r.window_end,
                      health: r.health,
                    }))}
                  />
                  <div className="space-y-0.5 md:text-right">
                    <HealthMark health={run.health} />
                    <p>{windowLabel(run.window_start, run.window_end)}</p>
                    <p className="text-muted">
                      {int(run.n_predictions)} predictions, {int(run.n_labeled)} with ground truth
                    </p>
                  </div>
                </div>
                {p.children(run)}
              </>
            ) : (
              waiting === 0 && (
                <Empty title="No monitoring runs yet">
                  Send predictions for this version, then run monitoring to compare them with the
                  reference data.
                </Empty>
              )
            )}
          </>
        );
      }}
    </Loaded>
  );
}
