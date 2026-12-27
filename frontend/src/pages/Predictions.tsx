import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "../lib/api";
import { dateTime, int, num, show, words } from "../lib/format";
import { useParamsState, type Picked } from "../lib/hooks";
import type { Page, Prediction } from "../lib/types";
import { cx, Empty, Facts, Field, Loaded, Pager, Section, Select, Table, type Column } from "../ui";
import { VersionScope } from "../ui/VersionScope";

const LIMIT = 25;

export function Predictions() {
  return (
    <VersionScope
      title="Predictions"
      intro="Every recorded prediction with its inputs, and the true outcome once it is known."
    >
      {(x) => <View picked={x} />}
    </VersionScope>
  );
}

function columns(cls: boolean): Column<Prediction>[] {
  return [
    { key: "i", head: "ID", cell: (x) => x.prediction_id },
    {
      key: "t",
      head: "Time",
      cell: (x) => <span className="whitespace-nowrap">{dateTime(x.occurred_at)}</span>,
    },
    { key: "p", head: "Predicted", num: !cls, cell: (x) => show(x.predicted) },
    {
      key: "a",
      head: "Actual",
      num: !cls,
      cell: (x) => {
        if (x.actual == null) return <span className="text-muted">Unknown</span>;
        const wrong = cls && x.actual !== x.predicted;
        return (
          <span className={cx(wrong && "text-critical-ink font-semibold")}>
            {show(x.actual)}
            {wrong && " (wrong)"}
          </span>
        );
      },
    },
    ...(cls
      ? [
          {
            key: "c",
            head: "Confidence",
            num: true,
            cell: (x: Prediction) => num(x.confidence),
          },
        ]
      : []),
    {
      key: "l",
      head: "Latency",
      num: true,
      cell: (x) => (x.latency_ms == null ? "n/a" : `${num(x.latency_ms)} ms`),
    },
  ];
}

function View({ picked }: { picked: Picked }) {
  const cls = picked.model.task_type === "classification";
  const [params, set] = useParamsState();
  const [search, setSearch] = useState(params.get("search") ?? "");
  const offset = Number(params.get("offset") ?? 0);
  const outcome = params.get("outcome") ?? "";
  const sort = params.get("sort") ?? "newest";
  const q = useQuery({
    queryKey: ["predictions", picked.version.id, offset, outcome, sort, params.get("search")],
    queryFn: () =>
      api.get<Page<Prediction>>(`/versions/${picked.version.id}/predictions`, {
        limit: LIMIT,
        offset,
        outcome,
        sort,
        search: params.get("search"),
      }),
    placeholderData: keepPreviousData,
  });
  return (
    <>
      <form
        className="grid items-end gap-3 sm:grid-cols-3 lg:max-w-3xl"
        onSubmit={(e) => {
          e.preventDefault();
          set({ search: search.trim(), offset: null });
        }}
      >
        <Field
          label="Prediction ID starts with"
          type="search"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            if (!e.target.value) set({ search: null, offset: null });
          }}
        />
        <Select
          label="Outcome"
          value={outcome}
          onChange={(e) => set({ outcome: e.target.value, offset: null })}
          options={[
            { value: "", label: "All" },
            { value: "labeled", label: "With ground truth" },
            { value: "unlabeled", label: "Without ground truth" },
            ...(cls
              ? [
                  { value: "incorrect", label: "Incorrect" },
                  { value: "correct", label: "Correct" },
                ]
              : []),
          ]}
        />
        <Select
          label="Order"
          value={sort}
          onChange={(e) => set({ sort: e.target.value, offset: null })}
          options={[
            { value: "newest", label: "Newest first" },
            { value: "oldest", label: "Oldest first" },
            cls
              ? { value: "least_confident", label: "Least confident first" }
              : { value: "largest_error", label: "Largest error first" },
            { value: "slowest", label: "Slowest first" },
          ]}
        />
      </form>
      <Section title="Records" note={q.data && `${int(q.data.total)} match`}>
        <Loaded query={q} rows={10}>
          {(d) => {
            const p = d.items.find((x) => String(x.id) === params.get("p")) ?? d.items[0];
            if (!p)
              return (
                <Empty title="No predictions match">Change the filters or send predictions.</Empty>
              );
            const details: [string, string][] = [
              ...Object.entries(p.features).map(([k, v]): [string, string] => [k, show(v)]),
              ["Received through", p.source],
              ...(p.actual_at
                ? [["Label recorded", dateTime(p.actual_at)] as [string, string]]
                : []),
              ...Object.entries(p.metadata).map(([k, v]): [string, string] => [words(k), show(v)]),
            ];
            return (
              <div className="grid items-start gap-x-10 gap-y-8 xl:grid-cols-[3fr_2fr]">
                <div className="min-w-0">
                  <Table
                    inset
                    label="Predictions"
                    rows={d.items}
                    rowKey={(x) => x.id}
                    selected={p.id}
                    onSelect={(x) => set({ p: String(x.id) })}
                    columns={columns(cls)}
                  />
                  <Pager
                    total={d.total}
                    offset={offset}
                    limit={LIMIT}
                    onChange={(o) => set({ offset: o ? String(o) : null, p: null })}
                  />
                </div>
                <div>
                  <div className="mb-3 flex items-baseline justify-between gap-4">
                    <h3 className="font-semibold">{p.prediction_id}</h3>
                    <Link
                      className="underline underline-offset-4"
                      to={`/explain?v=${picked.version.id}&p=${p.id}`}
                    >
                      Explain this prediction
                    </Link>
                  </div>
                  <Facts items={details} />
                </div>
              </div>
            );
          }}
        </Loaded>
      </Section>
    </>
  );
}
