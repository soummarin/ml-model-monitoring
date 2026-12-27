import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Histogram } from "../charts";
import { api } from "../lib/api";
import { bytes, dateTime, int, num, pct, words } from "../lib/format";
import { useAction, useModels, useParamsState, useUser } from "../lib/hooks";
import type { Dataset, DatasetDetail, IngestionFailure, Page } from "../lib/types";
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

export function Datasets() {
  const [params, set] = useParamsState();
  const { canEdit } = useUser();
  const [dialog, setDialog] = useState<"reference" | "production" | "labels" | null>(null);
  const [modelId, setModelId] = useState("");
  const models = useModels();
  const names = new Map(models.data?.map((m) => [m.id, m.name]));
  const datasets = useQuery({
    queryKey: ["datasets", "all"],
    queryFn: () => api.get<Dataset[]>("/datasets"),
  });
  const failures = useQuery({
    queryKey: ["failures"],
    queryFn: () => api.get<Page<IngestionFailure>>("/ingestion-failures", { limit: 20 }),
  });
  const id = params.get("id") ?? datasets.data?.[0]?.id;
  const close = () => setDialog(null);
  return (
    <>
      <PageHeader
        title="Datasets"
        intro="Reference data sets the baseline. Production files add predictions to a version."
        actions={
          canEdit && (
            <>
              <Button onClick={() => setDialog("labels")}>Upload labels</Button>
              <Button onClick={() => setDialog("reference")}>Upload reference data</Button>
              <Button variant="primary" onClick={() => setDialog("production")}>
                Upload production data
              </Button>
            </>
          )
        }
      />
      <div className="space-y-5">
        <Section title="Files">
          <Loaded query={datasets}>
            {(rows) =>
              rows.length === 0 ? (
                <Empty title="No files yet">
                  Register a model first, then upload the data it was validated on.
                </Empty>
              ) : (
                <Table
                  label="Files"
                  rows={rows}
                  rowKey={(d) => d.id}
                  selected={id}
                  onSelect={(d) => set({ id: d.id })}
                  columns={[
                    { key: "n", head: "Name", cell: (d) => d.name },
                    { key: "m", head: "Model", cell: (d) => names.get(d.model_id) ?? "n/a" },
                    { key: "k", head: "Kind", cell: (d) => words(d.kind) },
                    { key: "r", head: "Rows", num: true, cell: (d) => int(d.row_count) },
                    { key: "s", head: "Size", num: true, cell: (d) => bytes(d.size_bytes) },
                    { key: "d", head: "Uploaded", cell: (d) => dateTime(d.created_at) },
                  ]}
                />
              )
            }
          </Loaded>
        </Section>
        {id && <Profile key={id} id={id} />}
        <Section
          title="Rejected input"
          note="Invalid files and events are refused in full and listed here."
        >
          <Loaded query={failures}>
            {(f) =>
              f.items.length === 0 ? (
                <Empty title="Nothing has been rejected" />
              ) : (
                <Table
                  label="Rejected input"
                  rows={f.items}
                  rowKey={(x) => x.id}
                  columns={[
                    {
                      key: "t",
                      head: "Time",
                      cell: (x) => (
                        <span className="whitespace-nowrap">{dateTime(x.created_at)}</span>
                      ),
                    },
                    { key: "s", head: "Source", cell: (x) => x.source },
                    { key: "r", head: "Reason", cell: (x) => x.reason },
                  ]}
                />
              )
            }
          </Loaded>
        </Section>
      </div>
      <Dialog title="Upload reference data" open={dialog === "reference"} onClose={close}>
        <div className="space-y-4">
          <Select
            label="Model"
            value={modelId}
            onChange={(e) => setModelId(e.target.value)}
            options={[
              { value: "", label: "Choose a model" },
              ...(models.data ?? []).map((m) => ({ value: m.id, label: m.name })),
            ]}
          />
          {modelId && <UploadReference modelId={modelId} onDone={close} />}
        </div>
      </Dialog>
      <Dialog title="Upload production data" open={dialog === "production"} onClose={close}>
        <UploadToVersion kind="production" onDone={close} />
      </Dialog>
      <Dialog title="Upload labels" open={dialog === "labels"} onClose={close}>
        <UploadToVersion kind="labels" onDone={close} />
      </Dialog>
    </>
  );
}

function Profile({ id }: { id: string }) {
  const [column, setColumn] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["dataset", id],
    queryFn: () => api.get<DatasetDetail>(`/datasets/${id}`),
  });
  return (
    <Section
      title={q.data ? `Profile of ${q.data.name}` : "Profile"}
      note={
        q.data &&
        `${int(q.data.profile.duplicate_rows)} duplicate rows, ${int(q.data.profile.missing_cells)} missing cells`
      }
    >
      <Loaded query={q} rows={8}>
        {(d) => {
          const c = d.profile.columns.find((x) => x.name === column) ?? d.profile.columns[0]!;
          return (
            <>
              {d.profile.warnings.length > 0 && (
                <ul className="border-warning mb-4 space-y-1 border-l-4 pl-3">
                  {d.profile.warnings.map((w) => (
                    <li key={w}>{w}</li>
                  ))}
                </ul>
              )}
              <div className="grid gap-x-10 gap-y-8 xl:grid-cols-[3fr_2fr]">
                <Table
                  inset
                  label="Columns"
                  rows={d.profile.columns}
                  rowKey={(x) => x.name}
                  selected={c.name}
                  onSelect={(x) => setColumn(x.name)}
                  columns={[
                    { key: "n", head: "Column", cell: (x) => x.name },
                    { key: "r", head: "Role", cell: (x) => words(x.role) },
                    { key: "k", head: "Kind", cell: (x) => words(x.kind) },
                    { key: "m", head: "Missing", num: true, cell: (x) => pct(x.missing_share) },
                    { key: "d", head: "Distinct", num: true, cell: (x) => int(x.distinct) },
                  ]}
                />
                <div className="min-w-0">
                  <h3 className="mb-3 font-semibold">{c.name}</h3>
                  {c.histogram && c.summary ? (
                    <div className="space-y-4">
                      <Histogram label={`Distribution of ${c.name}`} {...c.histogram} />
                      <Facts
                        items={[
                          ["Mean", num(c.summary.mean)],
                          ["Standard deviation", num(c.summary.std)],
                          ["Median", num(c.summary.p50)],
                          ["Range", `${num(c.summary.min)} to ${num(c.summary.max)}`],
                        ]}
                      />
                    </div>
                  ) : (
                    <Facts
                      items={(c.top_values ?? []).map((t) => [
                        t.value,
                        `${int(t.count)} (${pct(t.count / d.row_count)})`,
                      ])}
                    />
                  )}
                </div>
              </div>
            </>
          );
        }}
      </Loaded>
    </Section>
  );
}

const REFRESH = [["datasets"], ["models"], ["overview"], ["failures"]];

export function UploadReference({ modelId, onDone }: { modelId: string; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [f, setF] = useState({ name: "", target: "", categorical: "", ignore: "" });
  const upload = useAction(() => {
    const body = new FormData();
    body.append("file", file!);
    for (const [k, v] of Object.entries(f)) body.append(k, v);
    return api.post<Dataset>(`/models/${modelId}/reference-datasets`, body);
  }, REFRESH);
  const bind = (k: keyof typeof f) => ({
    value: f[k],
    onChange: (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value }),
  });
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        upload.mutate(undefined, { onSuccess: onDone });
      }}
    >
      <Field
        label="CSV file"
        type="file"
        accept=".csv,text/csv"
        required
        onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        hint="Use held-out data. Training rows make the baseline look better than it is."
      />
      <Field label="Name" required {...bind("name")} />
      <Field
        label="Target column"
        {...bind("target")}
        hint="The true outcome. Needed for a performance baseline."
      />
      <Field
        label="Categorical columns"
        {...bind("categorical")}
        hint="Text columns are found automatically. List numeric codes here, separated by commas."
      />
      <Field label="Columns to ignore" {...bind("ignore")} hint="For example, identifiers." />
      <ErrorNote error={upload.error} />
      <Button type="submit" variant="primary" busy={upload.isPending}>
        Upload file
      </Button>
    </form>
  );
}

function UploadToVersion({ kind, onDone }: { kind: "production" | "labels"; onDone: () => void }) {
  const models = useModels();
  const options = (models.data ?? []).flatMap((m) =>
    m.versions.map((v) => ({ value: v.id, label: `${m.name} ${v.version}` })),
  );
  const [version, setVersion] = useState("");
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const target = version || options[0]?.value;
  const upload = useAction(async () => {
    const body = new FormData();
    body.append("file", file!);
    if (kind === "labels") {
      const r = await api.post<{ updated: number; unknown_prediction_ids: string[] }>(
        `/versions/${target}/labels/csv`,
        body,
      );
      const unknown = r.unknown_prediction_ids.slice(0, 5).join(", ");
      return [
        `${int(r.updated)} predictions labeled.`,
        ...(unknown ? [`No prediction exists for: ${unknown}.`] : []),
      ];
    }
    body.append("name", name);
    const r = await api.post<{ accepted: number; duplicates: number; warnings: string[] }>(
      `/versions/${target}/production-data`,
      body,
    );
    return [
      `${int(r.accepted)} predictions stored, ${int(r.duplicates)} duplicates skipped.`,
      ...r.warnings,
    ];
  }, REFRESH);
  if (upload.data)
    return (
      <div className="space-y-4" role="status">
        <ul className="space-y-1">
          {upload.data.map((m) => (
            <li key={m}>{m}</li>
          ))}
        </ul>
        <Button variant="primary" onClick={onDone}>
          Done
        </Button>
      </div>
    );
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        upload.mutate(undefined);
      }}
    >
      <Select
        label="Model version"
        value={target}
        onChange={(e) => setVersion(e.target.value)}
        options={options}
      />
      {kind === "production" && (
        <Field label="Name" required value={name} onChange={(e) => setName(e.target.value)} />
      )}
      <Field
        label="CSV file"
        type="file"
        accept=".csv,text/csv"
        required
        onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        hint={
          kind === "production"
            ? "Needs prediction_id, timestamp, prediction and every feature. confidence, actual and latency_ms are optional."
            : "Needs prediction_id and actual."
        }
      />
      <ErrorNote error={upload.error} />
      <Button type="submit" variant="primary" busy={upload.isPending} disabled={!target}>
        Upload file
      </Button>
    </form>
  );
}
