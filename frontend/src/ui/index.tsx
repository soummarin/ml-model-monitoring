import {
  useEffect,
  useId,
  useRef,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
} from "react";
import { ApiError } from "../lib/api";
import type { Health, Severity } from "../lib/types";

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");

export function PageHeader(p: { title: string; intro?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
      <div>
        <h1>{p.title}</h1>
        {p.intro && <p className="text-muted mt-1.5 max-w-[68ch]">{p.intro}</p>}
      </div>
      {p.actions && <div className="flex flex-wrap gap-2">{p.actions}</div>}
    </header>
  );
}

export function Section(p: {
  title: string;
  note?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={cx("bg-surface border-line min-w-0 border", p.className)}>
      <div className="border-line flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 border-b px-4 py-2.5">
        <h2>{p.title}</h2>
        {p.note && <p className="text-muted text-[13px]">{p.note}</p>}
        {p.actions}
      </div>
      <div className="p-4">{p.children}</div>
    </section>
  );
}

type Variant = "primary" | "secondary" | "quiet";
export function Button({
  variant = "secondary",
  busy,
  className,
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; busy?: boolean }) {
  return (
    <button
      type="button"
      {...rest}
      disabled={rest.disabled || busy}
      className={cx(
        "inline-flex h-9 items-center justify-center gap-2 px-3.5 font-medium whitespace-nowrap disabled:opacity-50",
        variant === "primary" && "bg-ink text-surface hover:opacity-85",
        variant === "secondary" && "border-line-strong bg-surface hover:bg-hover border",
        variant === "quiet" && "hover:bg-hover underline underline-offset-4",
        className,
      )}
    >
      {busy ? "Working…" : children}
    </button>
  );
}

const control =
  "h-9 w-full border border-line-strong bg-surface px-2.5 text-sm text-ink disabled:opacity-60";

export function Field({
  label,
  hint,
  ...rest
}: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1 block font-medium">
        {label}
      </label>
      <input
        id={id}
        aria-describedby={hint ? `${id}-h` : undefined}
        {...rest}
        className={cx(control, rest.type === "file" && "h-auto py-1.5")}
      />
      {hint && (
        <p id={`${id}-h`} className="text-muted mt-1 text-[13px]">
          {hint}
        </p>
      )}
    </div>
  );
}

export function Select({
  label,
  hideLabel,
  options,
  ...rest
}: SelectHTMLAttributes<HTMLSelectElement> & {
  label: string;
  hideLabel?: boolean;
  options: { value: string; label: string }[];
}) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className={hideLabel ? "sr-only" : "mb-1 block font-medium"}>
        {label}
      </label>
      <select id={id} {...rest} className={control}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </div>
  );
}

const HEALTH: Record<Health, { label: string; color: string; level: number }> = {
  healthy: { label: "Healthy", color: "var(--good)", level: 1 },
  warning: { label: "Warning", color: "var(--warning)", level: 2 },
  critical: { label: "Critical", color: "var(--critical)", level: 3 },
  insufficient_data: { label: "Not enough data", color: "var(--line-strong)", level: 0 },
};
export const healthInfo = (h: Health) => HEALTH[h];

/** Severity is encoded by bar count as well as colour. */
export function LevelIcon({ level, color }: { level: number; color: string }) {
  return (
    <svg width="13" height="12" viewBox="0 0 13 12" aria-hidden className="shrink-0">
      {[0, 1, 2].map((i) => (
        <rect
          key={i}
          x={i * 4.5}
          y={8 - i * 4}
          width="3.5"
          height={4 + i * 4}
          fill={i < level ? color : "var(--line)"}
        />
      ))}
    </svg>
  );
}
export function HealthMark({ health }: { health: Health | null }) {
  const h = HEALTH[health ?? "insufficient_data"];
  return (
    <span className="inline-flex items-center gap-1.5 font-medium whitespace-nowrap">
      <LevelIcon level={h.level} color={h.color} />
      {health ? h.label : "Not evaluated"}
    </span>
  );
}
export const SeverityMark = ({ severity }: { severity: Severity }) => (
  <HealthMark health={severity} />
);

export function Skeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div role="status" aria-label="Loading" className="space-y-2.5">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="bg-hover h-5" style={{ width: `${95 - ((i * 17) % 40)}%` }} />
      ))}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="py-6">
      <p className="font-semibold">{title}</p>
      {children && <div className="text-muted mt-1 max-w-[62ch]">{children}</div>}
    </div>
  );
}

export function ErrorNote({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  if (!error) return null;
  const e = error as ApiError;
  const details = Array.isArray(e.details) ? (e.details as Record<string, unknown>[]) : [];
  return (
    <div role="alert" className="border-critical bg-surface border-l-4 py-2.5 pr-3 pl-3">
      <p className="font-medium">{e.message}</p>
      {details.length > 1 || (details[0] && "line" in details[0]) ? (
        <ul className="text-muted mt-1 list-inside list-disc text-[13px]">
          {details.slice(0, 5).map((d, i) => (
            <li key={i}>
              {"line" in d ? `Line ${d.line}: ` : d.prediction_id ? `${d.prediction_id}: ` : ""}
              {String(d.error)}
            </li>
          ))}
        </ul>
      ) : null}
      {onRetry && (
        <Button variant="quiet" className="-ml-3.5" onClick={onRetry}>
          Try again
        </Button>
      )}
    </div>
  );
}

/** Loading, error and data states for one query. */
export function Loaded<T>(p: {
  query: { data: T | undefined; error: unknown; refetch: () => unknown };
  rows?: number;
  children: (data: T) => ReactNode;
}) {
  if (p.query.data !== undefined) return <>{p.children(p.query.data)}</>;
  if (p.query.error)
    return <ErrorNote error={p.query.error} onRetry={() => void p.query.refetch()} />;
  return <Skeleton rows={p.rows} />;
}

export function Dialog(p: {
  title: string;
  open: boolean;
  onClose: () => void;
  wide?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (p.open && d && !d.open) d.showModal();
    if (!p.open && d?.open) d.close();
  }, [p.open]);
  return (
    <dialog
      ref={ref}
      onClose={p.onClose}
      aria-label={p.title}
      className={cx(
        "border-line-strong bg-surface text-ink m-auto max-h-[92vh] w-full border p-0 backdrop:bg-black/45",
        p.wide ? "max-w-6xl" : "max-w-xl",
      )}
    >
      {p.open && (
        <>
          <div className="border-line flex items-center justify-between border-b py-2.5 pr-2 pl-5">
            <h2>{p.title}</h2>
            <Button variant="quiet" onClick={p.onClose}>
              Close
            </Button>
          </div>
          <div className="p-5">{p.children}</div>
        </>
      )}
    </dialog>
  );
}

export interface Column<T> {
  key: string;
  head: string;
  num?: boolean;
  cell: (row: T) => ReactNode;
}
export function Table<T>(p: {
  label: string;
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string | number;
  onSelect?: (row: T) => void;
  selected?: string | number | null;
  /** Keep the table inside its container instead of running to the section edge. */
  inset?: boolean;
}) {
  return (
    <div className={cx("overflow-x-auto", !p.inset && "-mx-4 -my-4")}>
      <table aria-label={p.label} className="w-full border-collapse">
        <thead>
          <tr className="border-line border-b text-left">
            {p.columns.map((c) => (
              <th
                key={c.key}
                scope="col"
                className={cx(
                  "text-muted px-3 py-2 font-medium whitespace-nowrap first:pl-4 last:pr-4",
                  c.num && "text-right",
                )}
              >
                {c.head}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {p.rows.map((r) => {
            const k = p.rowKey(r);
            return (
              <tr
                key={k}
                onClick={p.onSelect && (() => p.onSelect!(r))}
                className={cx(
                  "border-line border-b last:border-0",
                  p.onSelect && "hover:bg-hover cursor-pointer",
                  p.selected === k && "bg-hover",
                )}
              >
                {p.columns.map((c, i) => (
                  <td
                    key={c.key}
                    className={cx(
                      "px-3 py-2 first:pl-4 last:pr-4",
                      c.num && "text-right whitespace-nowrap",
                    )}
                  >
                    {i === 0 && p.onSelect ? (
                      <button
                        type="button"
                        aria-pressed={p.selected === k}
                        className="text-left font-medium underline-offset-4 hover:underline"
                        onClick={(e) => {
                          e.stopPropagation();
                          p.onSelect!(r);
                        }}
                      >
                        {c.cell(r)}
                      </button>
                    ) : (
                      c.cell(r)
                    )}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[max-content_minmax(0,1fr)] content-start gap-x-6 gap-y-1.5">
      {items.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted">{k}</dt>
          <dd className="min-w-0 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Pager(p: {
  total: number;
  offset: number;
  limit: number;
  onChange: (offset: number) => void;
}) {
  if (p.total <= p.limit) return null;
  return (
    <div className="mt-6 flex items-center justify-between">
      <span className="text-muted">
        {p.offset + 1} to {Math.min(p.total, p.offset + p.limit)} of {p.total.toLocaleString("en")}
      </span>
      <div className="flex gap-2">
        <Button disabled={p.offset === 0} onClick={() => p.onChange(p.offset - p.limit)}>
          Previous
        </Button>
        <Button
          disabled={p.offset + p.limit >= p.total}
          onClick={() => p.onChange(p.offset + p.limit)}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
