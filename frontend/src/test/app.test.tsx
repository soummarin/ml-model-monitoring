import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { MemoryRouter } from "react-router";
import { App } from "../App";
import type { Role } from "../lib/types";

// These tests check how the client talks to the API. e2e/ runs against the real backend.
let role: Role = "engineer";
let alertStatus = "open";
const alert = () => ({
  id: "al1",
  model_id: "m1",
  model_name: "churn",
  version_id: "v1",
  version: "1.0.0",
  run_id: "r1",
  kind: "data_drift",
  severity: "warning",
  status: alertStatus,
  message: "4 of 19 features drifted.",
  evidence: { threshold: 0.15 },
  occurrences: 2,
  created_at: "2026-01-01T00:00:00Z",
  last_seen_at: "2026-01-02T00:00:00Z",
});
const version = {
  id: "v1",
  model_id: "m1",
  version: "1.0.0",
  is_active: true,
  algorithm: "LR",
};
const model = {
  id: "m1",
  name: "churn",
  description: "",
  task_type: "classification",
  is_active: true,
  versions: [version],
  created_at: "2026-01-01T00:00:00Z",
  config: { window_hours: 24, primary_metric: "f1" },
};
const authed = (r: Request) => r.headers.get("authorization") === "Bearer good";
const seen: { path: string; body: unknown }[] = [];

const server = setupServer(
  http.post("*/api/v1/auth/login", async ({ request }) => {
    const f = new URLSearchParams(await request.text());
    return f.get("password") === "right"
      ? HttpResponse.json({ access_token: "good", expires_in: 60 })
      : HttpResponse.json(
          { error: { code: "unauthorized", message: "Email or password is incorrect." } },
          { status: 401 },
        );
  }),
  http.get("*/api/v1/auth/me", ({ request }) =>
    authed(request)
      ? HttpResponse.json({ id: "u", email: "a@b.co", role, is_active: true, created_at: "" })
      : HttpResponse.json({ error: { message: "Expired" } }, { status: 401 }),
  ),
  http.get("*/api/v1/models", () => HttpResponse.json([model])),
  http.get("*/api/v1/overview", () =>
    HttpResponse.json({
      versions: [],
      alerts: {},
      health: { healthy: 0, warning: 0, critical: 0, insufficient_data: 0 },
      predictions_24h: 0,
    }),
  ),
  http.get("*/api/v1/alerts", () => HttpResponse.json({ items: [alert()], total: 1 })),
  http.get("*/api/v1/alerts/al1", () => HttpResponse.json({ ...alert(), events: [] })),
  http.post("*/api/v1/alerts/al1/acknowledge", async ({ request }) => {
    seen.push({ path: "ack", body: await request.json() });
    alertStatus = "acknowledged";
    return HttpResponse.json({ ...alert(), events: [] });
  }),
  http.get("*/api/v1/versions/v1/performance", () =>
    HttpResponse.json({
      status: "labels_unavailable",
      reason: "No ground-truth labels exist for this period.",
      predictions: 211,
      evaluated_rows: 211,
      labeled: 0,
      min_labels: 50,
      primary_metric: "f1",
      result: null,
      primary: null,
      baseline: null,
      latency: null,
      trend: [],
    }),
  ),
);

beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterAll(() => server.close());
beforeEach(() => {
  sessionStorage.clear();
  role = "engineer";
  alertStatus = "open";
  seen.length = 0;
});

function open(path: string, signedIn = true) {
  if (signedIn) sessionStorage.setItem("modelpulse.token", "good");
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test("signing in: a wrong password explains itself, the right one opens the app", async () => {
  open("/", false);
  await userEvent.type(screen.getByLabelText("Email"), "a@b.co");
  await userEvent.type(screen.getByLabelText("Password"), "wrong");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Email or password is incorrect.");
  await userEvent.clear(screen.getByLabelText("Password"));
  await userEvent.type(screen.getByLabelText("Password"), "right");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
  expect(await screen.findByText("No models registered")).toBeInTheDocument();
});

test("an expired session returns to the sign-in page", async () => {
  sessionStorage.setItem("modelpulse.token", "stale");
  open("/", false);
  expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
  expect(sessionStorage.getItem("modelpulse.token")).toBeNull();
});

test("acknowledging an alert sends the note and refreshes the status", async () => {
  open("/alerts");
  await userEvent.type(await screen.findByLabelText("Note"), "On it");
  await userEvent.click(screen.getByRole("button", { name: "Acknowledge" }));
  await waitFor(() => expect(seen).toEqual([{ path: "ack", body: { note: "On it" } }]));
  const table = screen.getByRole("table", { name: "Alerts" });
  await waitFor(() => expect(within(table).getByText("Acknowledged")).toBeInTheDocument());
  expect(screen.queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
});

test("viewers can read alerts but get no actions", async () => {
  role = "viewer";
  open("/alerts");
  expect(await screen.findByText("Alert limit")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
});

test("performance without labels says so and shows no score", async () => {
  open("/performance?v=v1");
  expect(await screen.findByText("Labels are not available for this period")).toBeInTheDocument();
  expect(screen.queryByRole("table", { name: "Scores" })).not.toBeInTheDocument();
});
