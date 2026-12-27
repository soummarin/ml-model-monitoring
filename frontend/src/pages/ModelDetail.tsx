import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { api } from "../lib/api";
import { bytes, dateTime, day, int, metricName, num, orderedMetrics, words } from "../lib/format";
import { useAction, useUser } from "../lib/hooks";
import type { AlertRule, Dataset, Metrics, Model, MonitoringConfig, Version } from "../lib/types";
import {
  Button,
  Dialog,
  Empty,
  ErrorNote,
  Facts,
  Field,
  Loaded,
  PageHeader,
  Section,
  Select,
  Table,
} from "../ui";
import { UploadReference } from "./Datasets";

export function ModelDetail() {
  const { id = "" } = useParams();
  const { canEdit } = useUser();
  const [dialog, setDialog] = useState<"reference" | "version" | null>(null);
  const model = useQuery({
    queryKey: ["models", id],
    queryFn: () => api.get<Model>(`/models/${id}`),
  });
  const datasets = useQuery({
    queryKey: ["datasets", id],
    queryFn: () => api.get<Dataset[]>("/datasets", { model_id: id }),
  });
  const toggle = useAction(
    (active: boolean) => api.patch<Model>(`/models/${id}`, { is_active: active }),
    [["models"], ["overview"]],
  );
  const refs = datasets.data?.filter((d) => d.kind === "reference") ?? [];
  return (
    <Loaded query={model}>
      {(m) => (
        <>
          <PageHeader
            title={m.name}
            intro={m.description || "No description."}
            actions={
              canEdit && (
                <>
                  <Button busy={toggle.isPending} onClick={() => toggle.mutate(!m.is_active)}>
                    {m.is_active ? "Deactivate model" : "Activate model"}
                  </Button>
                  <Button onClick={() => setDialog("reference")}>Upload reference data</Button>
                  <Button
                    variant="primary"
                    disabled={refs.length === 0}
                    title={refs.length ? undefined : "Upload a reference dataset first"}
                    onClick={() => setDialog("version")}
                  >
                    Add version
                  </Button>
                </>
              )
            }
          />
          <div className="space-y-5">
            <Section
              title="Versions"
              note={`${words(m.task_type)}${m.is_active ? "" : ", deactivated"}`}
            >
              {m.versions.length === 0 ? (
                <Empty title="No versions yet">
                  {refs.length
                    ? "Add a version and upload its model file."
                    : "Upload a reference dataset first. It defines the feature schema and the baseline."}
                </Empty>
              ) : (
                <div className="divide-line -my-4 divide-y">
                  {m.versions.map((v) => (
                    <VersionRow
                      key={v.id}
                      v={v}
                      reference={refs.find((r) => r.id === v.reference_dataset_id)}
                    />
                  ))}
                </div>
              )}
            </Section>
            <Section title="Datasets">
              <Loaded query={datasets}>
                {(rows) =>
                  rows.length === 0 ? (
                    <Empty title="No datasets yet" />
                  ) : (
                    <Table
                      label="Datasets"
                      rows={rows}
                      rowKey={(d) => d.id}
                      columns={[
                        {
                          key: "n",
                          head: "Name",
                          cell: (d) => (
                            <Link
                              className="font-medium underline-offset-4 hover:underline"
                              to={`/datasets?id=${d.id}`}
                            >
                              {d.name}
                            </Link>
                          ),
                        },
                        { key: "k", head: "Kind", cell: (d) => words(d.kind) },
                        { key: "r", head: "Rows", num: true, cell: (d) => int(d.row_count) },
                        { key: "c", head: "Columns", num: true, cell: (d) => int(d.column_count) },
                        { key: "d", head: "Uploaded", cell: (d) => dateTime(d.created_at) },
                      ]}
                    />
                  )
                }
              </Loaded>
            </Section>
            <div className="grid items-start gap-5 xl:grid-cols-2">
              <Rules modelId={m.id} canEdit={canEdit} />
              <Detection key={JSON.stringify(m.config)} model={m} canEdit={canEdit} />
            </div>
          </div>
          <Dialog
            title="Upload reference data"
            open={dialog === "reference"}
            onClose={() => setDialog(null)}
          >
            <UploadReference modelId={m.id} onDone={() => setDialog(null)} />
          </Dialog>
          <Dialog title="Add a version" open={dialog === "version"} onClose={() => setDialog(null)}>
            <AddVersion model={m} references={refs} onDone={() => setDialog(null)} />
          </Dialog>
        </>
      )}
    </Loaded>
  );
}

function VersionRow({ v, reference }: { v: Version; reference?: Dataset }) {
  const { canEdit } = useUser();
  const toggle = useAction(
    () => api.patch<Version>(`/versions/${v.id}`, { is_active: !v.is_active }),
    [["models"], ["overview"]],
  );
  const upload = useAction(
    (file: File) => {
      const body = new FormData();
      body.append("file", file);
      return api.put<Version>(`/versions/${v.id}/artifact`, body);
    },
    [["models"], ["importance", v.id]],
  );
  const meta = v.training_metadata as {
    holdout_metrics?: Metrics;
    training_rows?: number;
    dataset?: string;
  };
  const training: [string, string][] = [];
  if (meta.training_rows) training.push(["Trained on", `${int(meta.training_rows)} rows`]);
  if (meta.holdout_metrics) {
    const m = meta.holdout_metrics;
    training.push([
      "Holdout result",
      orderedMetrics(m)
        .map((k) => `${metricName(k)} ${num(m[k])}`)
        .join(", "),
    ]);
  }
  if (meta.dataset) training.push(["Source", String(meta.dataset)]);
  return (
    <article className="grid gap-x-10 gap-y-3 py-4 lg:grid-cols-[13rem_1fr_1fr_auto]">
      <div>
        <h3 className="text-base font-semibold">{v.version}</h3>
        <p className="text-muted">{v.is_active ? "Active" : "Deactivated"}</p>
        <p className="mt-1 flex flex-wrap gap-x-3">
          <Link className="underline underline-offset-4" to={`/performance?v=${v.id}`}>
            Performance
          </Link>
          <Link className="underline underline-offset-4" to={`/drift?v=${v.id}`}>
            Drift
          </Link>
        </p>
      </div>
      <Facts
        items={[
          ["Algorithm", v.algorithm],
          ["Type", v.model_type],
          ["Framework", `${v.framework} ${v.framework_version}`],
          ["Registered", day(v.created_at)],
          ["Reference data", reference?.name ?? "n/a"],
        ]}
      />
      <div>
        <Facts
          items={[
            [
              "Model file",
              v.artifact ? (
                <span title={`SHA-256 ${v.artifact.sha256}`}>
                  {v.artifact.estimator}, {bytes(v.artifact.size_bytes)}
                </span>
              ) : (
                "None. Explanations are unavailable."
              ),
            ],
            ...training,
          ]}
        />
        <ErrorNote error={upload.error ?? toggle.error} />
      </div>
      {canEdit && (
        <div className="flex flex-col items-start gap-2">
          <Button busy={toggle.isPending} onClick={() => toggle.mutate(undefined)}>
            {v.is_active ? "Deactivate" : "Activate"}
          </Button>
          {!v.artifact && (
            <Field
              label="Upload model file"
              type="file"
              accept=".skops,.json,.ubj"
              disabled={upload.isPending}
              onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])}
            />
          )}
        </div>
      )}
    </article>
  );
}

function AddVersion(p: { model: Model; references: Dataset[]; onDone: () => void }) {
  const [f, setF] = useState({
    version: "",
    model_type: "",
    algorithm: "",
    framework: "scikit-learn",
    framework_version: "",
    reference_dataset_id: p.references[0]?.id ?? "",
    labels: "",
  });
  const [file, setFile] = useState<File | null>(null);
  const [created, setCreated] = useState<Version | null>(null);
  const save = useAction(async () => {
    const { labels, ...rest } = f;
    // If only the file was refused, retry the file instead of registering a duplicate.
    const v =
      created ??
      (await api.post<Version>(`/models/${p.model.id}/versions`, {
        ...rest,
        class_labels: labels ? labels.split(",").map((s) => s.trim()) : null,
      }));
    setCreated(v);
    if (file) {
      const body = new FormData();
      body.append("file", file);
      await api.put(`/versions/${v.id}/artifact`, body);
    }
  }, [["models"], ["overview"]]);
  const bind = (key: keyof typeof f) => ({
    value: f[key],
    disabled: created !== null,
    onChange: (e: { target: { value: string } }) => setF({ ...f, [key]: e.target.value }),
  });
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined, { onSuccess: p.onDone });
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Version" required placeholder="1.0.0" {...bind("version")} />
        <Field label="Algorithm" required {...bind("algorithm")} />
        <Field label="Model type" required placeholder="tree ensemble" {...bind("model_type")} />
        <Field label="Framework" required {...bind("framework")} />
        <Field label="Framework version" {...bind("framework_version")} />
        <Select
          label="Reference data"
          {...bind("reference_dataset_id")}
          options={p.references.map((r) => ({ value: r.id, label: r.name }))}
        />
      </div>
      {p.model.task_type === "classification" && (
        <Field
          label="Class labels in encoded order"
          placeholder="No, Yes"
          {...bind("labels")}
          hint="Only needed when the model outputs 0, 1, 2 instead of label names."
        />
      )}
      <Field
        label="Model file"
        type="file"
        accept=".skops,.json,.ubj"
        onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        hint="Optional. A .skops file or a native XGBoost .json or .ubj file. Pickle is refused because loading it can run code."
      />
      {created && save.error && (
        <p>The version was registered, but its file was refused. Choose another file or close.</p>
      )}
      <ErrorNote error={save.error} />
      <Button type="submit" variant="primary" busy={save.isPending}>
        {created ? "Upload file" : "Save version"}
      </Button>
    </form>
  );
}

const RULES: Record<string, { name: string; unit: string }> = {
  performance_degradation: { name: "Performance degradation", unit: "relative drop" },
  data_drift: { name: "Data drift", unit: "share of features" },
  prediction_drift: { name: "Prediction drift", unit: "effect size" },
  anomaly_frequency: { name: "Anomaly frequency", unit: "share of predictions" },
  missing_data: { name: "Missing production data", unit: "hours of silence" },
  ingestion_failures: { name: "Ingestion failures", unit: "failures in 24 h" },
};

function Rules({ modelId, canEdit }: { modelId: string; canEdit: boolean }) {
  const key = ["rules", modelId];
  const rules = useQuery({
    queryKey: key,
    queryFn: () => api.get<AlertRule[]>(`/models/${modelId}/alert-rules`),
  });
  const save = useAction(
    ({ id, ...body }: Partial<AlertRule> & { id: string }) =>
      api.patch<AlertRule>(`/alert-rules/${id}`, body),
    [key],
  );
  const name = (r: AlertRule) => RULES[r.kind]?.name ?? words(r.kind);
  return (
    <Section title="Alert rules" note="Changes apply from the next run.">
      <ErrorNote error={save.error} />
      <Loaded query={rules}>
        {(rows) => (
          <Table
            label="Alert rules"
            rows={rows}
            rowKey={(r) => r.id}
            columns={[
              { key: "n", head: "Condition", cell: name },
              {
                key: "t",
                head: "Alert at",
                cell: (r) => (
                  <span className="flex items-center gap-2">
                    <input
                      key={r.threshold}
                      type="number"
                      step="any"
                      min={0}
                      aria-label={`${name(r)} threshold`}
                      defaultValue={r.threshold}
                      disabled={!canEdit}
                      className="border-line-strong bg-surface h-8 w-20 border px-2"
                      onBlur={(e) => {
                        const v = e.target.valueAsNumber;
                        if (Number.isFinite(v) && v !== r.threshold)
                          save.mutate({ id: r.id, threshold: v });
                      }}
                    />
                    <span className="text-muted">{RULES[r.kind]?.unit}</span>
                  </span>
                ),
              },
              {
                key: "s",
                head: "Severity",
                cell: (r) => (
                  <Select
                    hideLabel
                    label={`${name(r)} severity`}
                    disabled={!canEdit}
                    value={r.severity}
                    onChange={(e) =>
                      save.mutate({ id: r.id, severity: e.target.value as AlertRule["severity"] })
                    }
                    options={[
                      { value: "warning", label: "Warning" },
                      { value: "critical", label: "Critical" },
                    ]}
                  />
                ),
              },
              {
                key: "e",
                head: "On",
                cell: (r) => (
                  <input
                    type="checkbox"
                    className="size-4 accent-[var(--ink)]"
                    aria-label={`${name(r)} enabled`}
                    checked={r.enabled}
                    disabled={!canEdit}
                    onChange={(e) => save.mutate({ id: r.id, enabled: e.target.checked })}
                  />
                ),
              },
            ]}
          />
        )}
      </Loaded>
    </Section>
  );
}

function Detection({ model, canEdit }: { model: Model; canEdit: boolean }) {
  const [c, setC] = useState<MonitoringConfig>(model.config);
  const save = useAction(
    () => api.patch<Model>(`/models/${model.id}`, { config: c }),
    [["models"]],
  );
  const cls = model.task_type === "classification";
  const field = (key: keyof MonitoringConfig, label: string, hint?: string) => (
    <Field
      label={label}
      hint={hint}
      type="number"
      step="any"
      disabled={!canEdit}
      value={(c[key] as number | null) ?? ""}
      onChange={(e) => setC({ ...c, [key]: e.target.value === "" ? null : e.target.valueAsNumber })}
    />
  );
  const metrics = cls
    ? ["f1", "accuracy", "precision", "recall", "roc_auc"]
    : ["rmse", "mae", "mse", "r2"];
  return (
    <Section title="Detection settings" note="Each run keeps a copy of the settings it used.">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(undefined);
        }}
      >
        <div className="grid gap-4 sm:grid-cols-2">
          {field("window_hours", "Window length in hours")}
          <Select
            label="Primary metric"
            disabled={!canEdit}
            value={c.primary_metric ?? ""}
            onChange={(e) => setC({ ...c, primary_metric: e.target.value })}
            options={metrics.map((m) => ({ value: m, label: metricName(m) }))}
          />
          {cls && (
            <Field
              label="Positive class"
              disabled={!canEdit}
              value={c.positive_class ?? ""}
              onChange={(e) => setC({ ...c, positive_class: e.target.value || null })}
            />
          )}
          {field("alpha", "Significance level", "Applied after correcting for many features.")}
          {field("psi_threshold", "PSI limit", "Practical limit for numeric features.")}
          {field("js_threshold", "JS distance limit", "Practical limit for categories.")}
          {field("missing_delta", "Missing-value change", "Smallest change that counts.")}
          {field("min_samples", "Minimum rows to test")}
          {field("min_labels", "Minimum labels to score")}
          {field("iqr_multiplier", "Outlier fence", "Multiples of the interquartile range.")}
          {field("isolation_quantile", "Isolation Forest cut-off")}
          {cls && field("low_confidence", "Low-confidence limit", "Leave empty to turn off.")}
        </div>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            className="size-4 accent-[var(--ink)]"
            checked={c.isolation_forest}
            disabled={!canEdit}
            onChange={(e) => setC({ ...c, isolation_forest: e.target.checked })}
          />
          Use Isolation Forest to find unusual combinations
        </label>
        <ErrorNote error={save.error} />
        {canEdit && (
          <Button type="submit" variant="primary" busy={save.isPending}>
            Save settings
          </Button>
        )}
      </form>
    </Section>
  );
}
