import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, session } from "../lib/api";
import { ago, day, words } from "../lib/format";
import { useAction, useUser } from "../lib/hooks";
import type { ApiKey, Role, User } from "../lib/types";
import {
  Button,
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

export function Settings() {
  const { user, isAdmin } = useUser();
  return (
    <>
      <PageHeader
        title="Settings"
        intro="Accounts and access. Detection settings and alert rules are on each model's page."
      />
      <div className="space-y-5">
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <Section title="Your account">
            <Facts
              items={[
                ["Email", user?.email],
                ["Role", words(user?.role ?? "")],
              ]}
            />
          </Section>
          <Password />
        </div>
        {isAdmin && (
          <>
            <Users />
            <Keys />
          </>
        )}
      </div>
    </>
  );
}

function Password() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const save = useAction(async () => {
    const t = await api.post<{ access_token: string }>("/auth/password", {
      current_password: current,
      new_password: next,
    });
    session.set(t.access_token);
    setCurrent("");
    setNext("");
  }, []);
  return (
    <Section title="Change password">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(undefined);
        }}
      >
        <Field
          label="Current password"
          type="password"
          autoComplete="current-password"
          required
          value={current}
          onChange={(e) => setCurrent(e.target.value)}
        />
        <Field
          label="New password"
          type="password"
          autoComplete="new-password"
          minLength={12}
          required
          value={next}
          onChange={(e) => setNext(e.target.value)}
          hint="At least 12 characters. Your other sessions are signed out."
        />
        <ErrorNote error={save.error} />
        {save.isSuccess && <p role="status">Password changed.</p>}
        <Button type="submit" busy={save.isPending}>
          Change password
        </Button>
      </form>
    </Section>
  );
}

const ROLES = [
  { value: "viewer", label: "Viewer: read only" },
  { value: "engineer", label: "Engineer: manage models and monitoring" },
  { value: "admin", label: "Admin: also manage access" },
];

function Users() {
  const { user } = useUser();
  const key = ["users"];
  const q = useQuery({ queryKey: key, queryFn: () => api.get<User[]>("/users") });
  const blank = { email: "", password: "", role: "viewer" };
  const [f, setF] = useState(blank);
  const add = useAction(() => api.post<User>("/users", f), [key]);
  const change = useAction(
    ({ id, ...body }: { id: string; role?: Role; is_active?: boolean }) =>
      api.patch<User>(`/users/${id}`, body),
    [key],
  );
  return (
    <Section title="People">
      <Loaded query={q}>
        {(rows) => (
          <Table
            inset
            label="People"
            rows={rows}
            rowKey={(u) => u.id}
            columns={[
              { key: "e", head: "Email", cell: (u) => u.email },
              {
                key: "r",
                head: "Role",
                cell: (u) => (
                  <Select
                    hideLabel
                    label={`Role of ${u.email}`}
                    value={u.role}
                    disabled={u.id === user?.id}
                    onChange={(e) => change.mutate({ id: u.id, role: e.target.value as Role })}
                    options={ROLES}
                  />
                ),
              },
              { key: "c", head: "Added", cell: (u) => day(u.created_at) },
              {
                key: "s",
                head: "Access",
                cell: (u) =>
                  u.id === user?.id ? (
                    "You"
                  ) : (
                    <Button onClick={() => change.mutate({ id: u.id, is_active: !u.is_active })}>
                      {u.is_active ? "Deactivate" : "Activate"}
                    </Button>
                  ),
              },
            ]}
          />
        )}
      </Loaded>
      <ErrorNote error={change.error} />
      <form
        className="border-line mt-5 space-y-4 border-t pt-4"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate(undefined, { onSuccess: () => setF(blank) });
        }}
      >
        <h3 className="font-semibold">Add a person</h3>
        <div className="grid gap-4 md:grid-cols-3">
          <Field
            label="Email"
            type="email"
            autoComplete="off"
            required
            value={f.email}
            onChange={(e) => setF({ ...f, email: e.target.value })}
          />
          <Field
            label="Initial password"
            type="password"
            autoComplete="new-password"
            minLength={12}
            required
            value={f.password}
            onChange={(e) => setF({ ...f, password: e.target.value })}
          />
          <Select
            label="Role"
            value={f.role}
            onChange={(e) => setF({ ...f, role: e.target.value })}
            options={ROLES}
          />
        </div>
        <ErrorNote error={add.error} />
        <Button type="submit" busy={add.isPending}>
          Add person
        </Button>
      </form>
    </Section>
  );
}

function Keys() {
  const key = ["api-keys"];
  const q = useQuery({ queryKey: key, queryFn: () => api.get<ApiKey[]>("/api-keys") });
  const blank = { name: "", role: "ingest" };
  const [f, setF] = useState(blank);
  const add = useAction(() => api.post<ApiKey & { key: string }>("/api-keys", f), [key]);
  const revoke = useAction((id: string) => api.delete<ApiKey>(`/api-keys/${id}`), [key]);
  return (
    <Section title="API keys" note="For services, sent in the X-API-Key header">
      {add.data && (
        <div role="status" className="border-ink mb-5 border-l-4 pl-3">
          <p className="font-medium">Copy this key now. It is not shown again.</p>
          <code className="mt-1 block break-all select-all">{add.data.key}</code>
        </div>
      )}
      <Loaded query={q}>
        {(rows) =>
          rows.length === 0 ? (
            <Empty title="No API keys">Create one for each service that sends predictions.</Empty>
          ) : (
            <Table
              inset
              label="API keys"
              rows={rows}
              rowKey={(k) => k.id}
              columns={[
                { key: "n", head: "Name", cell: (k) => k.name },
                { key: "p", head: "Starts with", cell: (k) => k.prefix },
                { key: "r", head: "Role", cell: (k) => words(k.role) },
                { key: "u", head: "Last used", cell: (k) => ago(k.last_used_at) },
                {
                  key: "x",
                  head: "Access",
                  cell: (k) =>
                    k.revoked_at ? (
                      "Revoked"
                    ) : (
                      <Button disabled={revoke.isPending} onClick={() => revoke.mutate(k.id)}>
                        Revoke
                      </Button>
                    ),
                },
              ]}
            />
          )
        }
      </Loaded>
      <ErrorNote error={revoke.error} />
      <form
        className="border-line mt-5 space-y-4 border-t pt-4"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate(undefined, { onSuccess: () => setF(blank) });
        }}
      >
        <h3 className="font-semibold">Create an API key</h3>
        <div className="grid gap-4 md:grid-cols-2">
          <Field
            label="Name"
            required
            maxLength={120}
            value={f.name}
            onChange={(e) => setF({ ...f, name: e.target.value })}
          />
          <Select
            label="Role"
            value={f.role}
            onChange={(e) => setF({ ...f, role: e.target.value })}
            options={[
              { value: "ingest", label: "Ingest: send predictions and labels only" },
              { value: "engineer", label: "Engineer: also run monitoring" },
              { value: "viewer", label: "Viewer: read only" },
            ]}
          />
        </div>
        <ErrorNote error={add.error} />
        <Button type="submit" busy={add.isPending}>
          Create API key
        </Button>
      </form>
    </Section>
  );
}
