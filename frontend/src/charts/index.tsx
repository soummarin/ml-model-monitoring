import type { ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { num, pct } from "../lib/format";

const axis = {
  stroke: "var(--line-strong)",
  tick: { fill: "var(--muted)", fontSize: 12 },
  tickLine: false,
} as const;
const grid = <CartesianGrid stroke="var(--line)" vertical={false} />;

export function Legend({
  items,
}: {
  items: { label: string; color: string; kind?: "line" | "box" | "dash" }[];
}) {
  return (
    <ul className="mb-2 flex flex-wrap gap-x-5 gap-y-1">
      {items.map((i) => (
        <li key={i.label} className="flex items-center gap-2">
          <svg width="16" height="10" aria-hidden>
            {i.kind === "box" ? (
              <rect width="16" height="10" fill={i.color} />
            ) : (
              <line
                x1="0"
                x2="16"
                y1="5"
                y2="5"
                stroke={i.color}
                strokeWidth="2"
                strokeDasharray={i.kind === "dash" ? "4 3" : undefined}
              />
            )}
          </svg>
          {i.label}
        </li>
      ))}
    </ul>
  );
}

function Tip({ title, rows }: { title: ReactNode; rows: [string, string][] }) {
  return (
    <div className="border-line-strong bg-surface border px-3 py-2 text-[13px] shadow-sm">
      <p className="font-semibold">{title}</p>
      {rows.map(([k, v]) => (
        <p key={k} className="flex justify-between gap-5">
          <span className="text-muted">{k}</span>
          <span>{v}</span>
        </p>
      ))}
    </div>
  );
}

function Frame({
  height = 240,
  label,
  children,
}: {
  height?: number;
  label: string;
  children: ReactNode;
}) {
  return (
    <div role="img" aria-label={label} style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        {children}
      </ResponsiveContainer>
    </div>
  );
}

export function TrendChart(p: {
  label: string;
  name: string;
  points: { x: string; y: number | null; detail?: [string, string][] }[];
  baseline?: number | null;
  height?: number;
}) {
  return (
    <>
      <Legend
        items={[
          { label: p.name, color: "var(--current)" },
          ...(p.baseline != null
            ? [
                {
                  label: `Reference baseline, ${num(p.baseline)}`,
                  color: "var(--reference)",
                  kind: "dash" as const,
                },
              ]
            : []),
        ]}
      />
      <Frame label={p.label} height={p.height}>
        <LineChart data={p.points} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
          {grid}
          <XAxis dataKey="x" {...axis} minTickGap={24} />
          <YAxis
            {...axis}
            axisLine={false}
            width={48}
            tickFormatter={(v: number) => num(v, 2)}
            domain={["auto", "auto"]}
          />
          <Tooltip
            isAnimationActive={false}
            content={({ active, payload }) => {
              const d = payload?.[0]?.payload as (typeof p.points)[number] | undefined;
              return active && d ? (
                <Tip title={d.x} rows={[[p.name, num(d.y)], ...(d.detail ?? [])]} />
              ) : null;
            }}
          />
          {p.baseline != null && (
            <ReferenceLine
              y={p.baseline}
              ifOverflow="extendDomain"
              stroke="var(--reference)"
              strokeWidth={2}
              strokeDasharray="6 4"
            />
          )}
          <Line
            dataKey="y"
            stroke="var(--current)"
            strokeWidth={2}
            dot={{ r: 4, fill: "var(--current)", stroke: "var(--surface)", strokeWidth: 2 }}
            isAnimationActive={false}
          />
        </LineChart>
      </Frame>
    </>
  );
}

/** Two distributions on shared bins: solid fill against an outline. */
export function OverlapHistogram(p: {
  label: string;
  edges: number[];
  base: number[];
  over: number[];
  names: [string, string];
  colors?: [string, string];
  height?: number;
}) {
  const [cBase, cOver] = p.colors ?? ["var(--reference)", "var(--current)"];
  const data = p.over.map((v, i) => ({
    x: num((p.edges[i]! + p.edges[i + 1]!) / 2),
    range: `${num(p.edges[i])} to ${num(p.edges[i + 1])}`,
    base: p.base[i]!,
    over: v,
  }));
  return (
    <>
      <Legend
        items={[
          { label: p.names[0], color: cBase },
          { label: p.names[1], color: cOver, kind: "box" },
        ]}
      />
      <Frame label={p.label} height={p.height ?? 200}>
        <ComposedChart
          data={data}
          barCategoryGap={1}
          margin={{ top: 4, right: 8, bottom: 0, left: 0 }}
        >
          {grid}
          <XAxis dataKey="x" {...axis} minTickGap={28} />
          <YAxis {...axis} axisLine={false} width={42} tickFormatter={(v: number) => pct(v, 0)} />
          <Tooltip
            isAnimationActive={false}
            cursor={{ fill: "var(--hover)" }}
            content={({ active, payload }) => {
              const d = payload?.[0]?.payload as (typeof data)[number] | undefined;
              return active && d ? (
                <Tip
                  title={d.range}
                  rows={[
                    [p.names[0], pct(d.base)],
                    [p.names[1], pct(d.over)],
                  ]}
                />
              ) : null;
            }}
          />
          <Bar dataKey="over" fill={cOver} isAnimationActive={false} />
          <Line
            dataKey="base"
            type="step"
            stroke={cBase}
            strokeWidth={2}
            dot={false}
            isAnimationActive={false}
          />
        </ComposedChart>
      </Frame>
    </>
  );
}

export function PairedBars(p: {
  label: string;
  rows: { name: string; a: number; b: number }[];
  names: [string, string];
  colors?: [string, string];
  format?: (v: number) => string;
}) {
  const [ca, cb] = p.colors ?? ["var(--reference)", "var(--current)"];
  const f = p.format ?? ((v: number) => pct(v));
  const max = Math.max(...p.rows.flatMap((r) => [r.a, r.b]), 1e-9);
  return (
    <div role="group" aria-label={p.label}>
      <Legend
        items={[
          { label: p.names[0], color: ca, kind: "box" },
          { label: p.names[1], color: cb, kind: "box" },
        ]}
      />
      <ul className="space-y-2.5">
        {p.rows.map((r) => (
          <li key={r.name} className="grid grid-cols-[minmax(7rem,30%)_1fr] items-center gap-3">
            <span className="truncate" title={r.name}>
              {r.name}
            </span>
            <span className="space-y-0.5">
              {(
                [
                  [r.a, ca],
                  [r.b, cb],
                ] as const
              ).map(([v, c], i) => (
                <span key={i} className="flex items-center gap-2 text-[13px] leading-none">
                  <span
                    className="block h-2.5"
                    style={{ width: `calc((100% - 4.5rem) * ${v / max})`, background: c }}
                  />
                  {f(v)}
                </span>
              ))}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Signed bars around zero. Blue raises the output and orange lowers it; the sign is printed. */
export function ContributionBars({
  rows,
}: {
  rows: { feature: string; value: string | number | null; contribution: number }[];
}) {
  const max = Math.max(...rows.map((r) => Math.abs(r.contribution)), 1e-12);
  return (
    <ul className="space-y-1.5" aria-label="Feature contributions">
      {rows.map((r) => {
        const w = (Math.abs(r.contribution) / max) * 50;
        const up = r.contribution >= 0;
        return (
          <li key={r.feature} className="grid grid-cols-[minmax(8rem,34%)_1fr_4.5rem] gap-3">
            <span className="truncate" title={`${r.feature} = ${r.value ?? "missing"}`}>
              {r.feature} <span className="text-muted">{r.value ?? "missing"}</span>
            </span>
            <span className="border-line relative block h-4 self-center border-x">
              <span className="bg-line-strong absolute inset-y-0 left-1/2 w-px" />
              <span
                className="absolute inset-y-0.5"
                style={{
                  width: `${w}%`,
                  left: up ? "50%" : `${50 - w}%`,
                  background: up ? "var(--current)" : "var(--other)",
                }}
              />
            </span>
            <span className="text-right">
              {up ? "+" : "−"}
              {num(Math.abs(r.contribution))}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

export function CurveChart(p: {
  label: string;
  points: [number, number][];
  x: string;
  y: string;
  chance?: "diagonal" | number;
}) {
  const data = p.points.map(([x, y]) => ({ x, y }));
  const dash = { stroke: "var(--reference)", strokeDasharray: "6 4" };
  return (
    <Frame label={p.label} height={260}>
      <LineChart data={data} margin={{ top: 8, right: 12, bottom: 18, left: 0 }}>
        {grid}
        <XAxis
          dataKey="x"
          type="number"
          domain={[0, 1]}
          {...axis}
          label={{ value: p.x, position: "bottom", offset: 0, fill: "var(--muted)", fontSize: 12 }}
        />
        <YAxis type="number" domain={[0, 1]} {...axis} axisLine={false} width={36} />
        <Tooltip
          isAnimationActive={false}
          content={({ active, payload }) => {
            const d = payload?.[0]?.payload as { x: number; y: number } | undefined;
            return active && d ? (
              <Tip title={`${p.x} ${num(d.x)}`} rows={[[p.y, num(d.y)]]} />
            ) : null;
          }}
        />
        {p.chance === "diagonal" && (
          <ReferenceLine
            segment={[
              { x: 0, y: 0 },
              { x: 1, y: 1 },
            ]}
            {...dash}
          />
        )}
        {typeof p.chance === "number" && <ReferenceLine y={p.chance} {...dash} />}
        <Line
          dataKey="y"
          stroke="var(--current)"
          strokeWidth={2}
          dot={false}
          isAnimationActive={false}
        />
      </LineChart>
    </Frame>
  );
}

export function Histogram({
  label,
  edges,
  counts,
  height = 200,
}: {
  label: string;
  edges: number[];
  counts: number[];
  height?: number;
}) {
  const data = counts.map((c, i) => ({
    x: num((edges[i]! + edges[i + 1]!) / 2),
    range: `${num(edges[i])} to ${num(edges[i + 1])}`,
    c,
  }));
  return (
    <Frame label={label} height={height}>
      <BarChart data={data} barCategoryGap={1} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
        {grid}
        <XAxis dataKey="x" {...axis} minTickGap={28} />
        <YAxis {...axis} axisLine={false} width={42} allowDecimals={false} />
        <Tooltip
          isAnimationActive={false}
          cursor={{ fill: "var(--hover)" }}
          content={({ active, payload }) => {
            const d = payload?.[0]?.payload as (typeof data)[number] | undefined;
            return active && d ? <Tip title={d.range} rows={[["Rows", String(d.c)]]} /> : null;
          }}
        />
        <Bar dataKey="c" fill="var(--current)" isAnimationActive={false} />
      </BarChart>
    </Frame>
  );
}

export function ResidualScatter({ points }: { points: [number, number][] }) {
  return (
    <Frame label="Residual against predicted value" height={260}>
      <ScatterChart margin={{ top: 8, right: 12, bottom: 18, left: 0 }}>
        {grid}
        <XAxis
          dataKey="x"
          type="number"
          {...axis}
          tickFormatter={(v: number) => num(v)}
          label={{
            value: "Predicted",
            position: "bottom",
            offset: 0,
            fill: "var(--muted)",
            fontSize: 12,
          }}
        />
        <YAxis dataKey="y" type="number" {...axis} axisLine={false} width={48} />
        <Tooltip
          isAnimationActive={false}
          content={({ active, payload }) => {
            const d = payload?.[0]?.payload as { x: number; y: number } | undefined;
            return active && d ? (
              <Tip title={`Predicted ${num(d.x)}`} rows={[["Residual", num(d.y)]]} />
            ) : null;
          }}
        />
        <ReferenceLine y={0} stroke="var(--reference)" strokeWidth={2} strokeDasharray="6 4" />
        <Scatter
          data={points.map(([x, y]) => ({ x, y }))}
          fill="var(--current)"
          fillOpacity={0.55}
          isAnimationActive={false}
        />
      </ScatterChart>
    </Frame>
  );
}
