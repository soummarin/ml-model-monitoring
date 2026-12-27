import { cx, healthInfo } from ".";
import { windowLabel } from "../lib/format";
import type { Health } from "../lib/types";

export interface StripCell {
  id: string;
  start: string;
  end: string;
  health: Health | null;
  note?: string;
}

const HEIGHT = [20, 34, 66, 100];

/**
 * Monitoring windows in time order, drawn like a chart recorder. Height and colour both carry
 * severity, so the pattern reads without colour vision.
 */
export function WindowStrip(p: {
  label: string;
  cells: StripCell[];
  selected?: string | null;
  onSelect: (id: string) => void;
  tall?: boolean;
}) {
  return (
    <div role="group" aria-label={p.label} className="flex items-end gap-0.5">
      {p.cells.map((c) => {
        const h = healthInfo(c.health ?? "insufficient_data");
        const on = p.selected === c.id;
        const text = `${windowLabel(c.start, c.end)}. ${c.health ? h.label : "Not evaluated"}.${c.note ? ` ${c.note}` : ""}`;
        return (
          <button
            key={c.id}
            type="button"
            aria-label={text}
            aria-pressed={on}
            title={text}
            onClick={() => p.onSelect(c.id)}
            className={cx(
              "hover:bg-hover flex max-w-9 min-w-2.5 flex-1 items-end border-b-2",
              p.tall ? "h-12" : "h-8",
              on ? "border-ink bg-hover" : "border-line",
            )}
          >
            <span
              className="block w-full"
              style={{
                height: `${HEIGHT[h.level]}%`,
                background:
                  h.level === 0
                    ? "repeating-linear-gradient(45deg, var(--line-strong) 0 1px, transparent 1px 4px)"
                    : h.color,
              }}
            />
          </button>
        );
      })}
    </div>
  );
}
