import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "../lib/api";
import { ErrorNote, Loaded, Table } from "../ui";
import { VerdictMark } from "../ui/Verdict";
import { WindowStrip } from "../ui/WindowStrip";

const cells = [
  { id: "a", start: "2026-01-01T00:00:00Z", end: "2026-01-02T00:00:00Z", health: "healthy" },
  { id: "b", start: "2026-01-02T00:00:00Z", end: "2026-01-03T00:00:00Z", health: "critical" },
] as const;

test("the window strip names each state in text and reports the selection", async () => {
  const onSelect = vi.fn();
  render(<WindowStrip label="Windows" cells={[...cells]} selected="b" onSelect={onSelect} />);
  const critical = screen.getByRole("button", { name: /Critical/ });
  expect(critical).toHaveAttribute("aria-pressed", "true");
  await userEvent.click(screen.getByRole("button", { name: /Healthy/ }));
  expect(onSelect).toHaveBeenCalledWith("a");
});

test("row errors from a rejected file are listed with their line numbers", () => {
  const e = new ApiError(422, "2 rows are invalid.", [
    { line: 4, error: "'x' must be a number" },
    { line: 9, error: "timestamp must be ISO 8601" },
  ]);
  render(<ErrorNote error={e} />);
  expect(screen.getByRole("alert")).toHaveTextContent("Line 4: 'x' must be a number");
  expect(screen.getByRole("alert")).toHaveTextContent("Line 9");
});

test("Loaded shows loading, then an error with a retry, then data", async () => {
  const refetch = vi.fn();
  const view = (q: { data?: string; error?: unknown }) => (
    <Loaded query={{ data: q.data, error: q.error ?? null, refetch }}>{(d) => <p>{d}</p>}</Loaded>
  );
  const { rerender } = render(view({}));
  expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument();
  rerender(view({ error: new ApiError(500, "Broken") }));
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(refetch).toHaveBeenCalled();
  rerender(view({ data: "Ready" }));
  expect(screen.getByText("Ready")).toBeInTheDocument();
});

test("selectable table rows are reachable by keyboard", async () => {
  const onSelect = vi.fn();
  render(
    <Table
      label="T"
      rows={["one", "two"]}
      rowKey={(r) => r}
      onSelect={onSelect}
      columns={[{ key: "n", head: "Name", cell: (r) => r }]}
    />,
  );
  await userEvent.tab();
  await userEvent.keyboard("{Enter}");
  expect(onSelect).toHaveBeenCalledExactlyOnceWith("one");
});

test("a significant but small change is not presented as drift", () => {
  render(<VerdictMark verdict="significant_but_small" />);
  expect(screen.getByText("Real but small")).toBeInTheDocument();
});
