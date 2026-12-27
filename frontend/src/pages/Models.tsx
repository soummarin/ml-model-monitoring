import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../lib/api";
import { day, words } from "../lib/format";
import { useAction, useModels, useUser } from "../lib/hooks";
import type { Model } from "../lib/types";
import {
  Button,
  Dialog,
  Empty,
  ErrorNote,
  Field,
  Loaded,
  PageHeader,
  Section,
  Select,
  Table,
} from "../ui";

export function Models() {
  const models = useModels();
  const { canEdit } = useUser();
  const [open, setOpen] = useState(false);
  return (
    <>
      <PageHeader
        title="Model registry"
        intro="Every model, its versions and the data each version is compared against."
        actions={
          canEdit && (
            <Button variant="primary" onClick={() => setOpen(true)}>
              Register model
            </Button>
          )
        }
      />
      <Section title="Models">
        <Loaded query={models}>
          {(rows) =>
            rows.length === 0 ? (
              <Empty title="No models registered">
                Register a model, upload its reference dataset, then add a version.
              </Empty>
            ) : (
              <Table
                label="Models"
                rows={rows}
                rowKey={(m) => m.id}
                columns={[
                  {
                    key: "n",
                    head: "Name",
                    cell: (m) => (
                      <Link
                        className="font-semibold whitespace-nowrap underline-offset-4 hover:underline"
                        to={`/models/${m.id}`}
                      >
                        {m.name}
                      </Link>
                    ),
                  },
                  { key: "t", head: "Task", cell: (m) => words(m.task_type) },
                  {
                    key: "v",
                    head: "Versions",
                    cell: (m) => m.versions.map((v) => v.version).join(", ") || "None",
                  },
                  {
                    key: "s",
                    head: "State",
                    cell: (m) => (m.is_active ? "Active" : "Deactivated"),
                  },
                  { key: "c", head: "Registered", cell: (m) => day(m.created_at) },
                  {
                    key: "d",
                    head: "Description",
                    cell: (m) => (
                      <span className="text-muted line-clamp-2 max-w-[60ch]">{m.description}</span>
                    ),
                  },
                ]}
              />
            )
          }
        </Loaded>
      </Section>
      <Dialog title="Register a model" open={open} onClose={() => setOpen(false)}>
        <RegisterModel />
      </Dialog>
    </>
  );
}

function RegisterModel() {
  const go = useNavigate();
  const [f, setF] = useState({ name: "", description: "", task: "classification", positive: "" });
  const create = useAction(
    () =>
      api.post<Model>("/models", {
        name: f.name,
        description: f.description,
        task_type: f.task,
        config:
          f.task === "classification" && f.positive ? { positive_class: f.positive.trim() } : {},
      }),
    [["models"], ["overview"]],
  );
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        create.mutate(undefined, { onSuccess: (m) => void go(`/models/${m.id}`) });
      }}
    >
      <Field
        label="Name"
        required
        maxLength={120}
        value={f.name}
        onChange={(e) => setF({ ...f, name: e.target.value })}
      />
      <Field
        label="Description"
        value={f.description}
        onChange={(e) => setF({ ...f, description: e.target.value })}
      />
      <Select
        label="Task"
        value={f.task}
        onChange={(e) => setF({ ...f, task: e.target.value })}
        options={[
          { value: "classification", label: "Classification" },
          { value: "regression", label: "Regression" },
        ]}
      />
      {f.task === "classification" && (
        <Field
          label="Positive class"
          value={f.positive}
          onChange={(e) => setF({ ...f, positive: e.target.value })}
          hint="For two-class models, the label that precision, recall and ROC AUC describe. Leave empty to average over classes."
        />
      )}
      <ErrorNote error={create.error} />
      <Button type="submit" variant="primary" busy={create.isPending}>
        Register
      </Button>
    </form>
  );
}
