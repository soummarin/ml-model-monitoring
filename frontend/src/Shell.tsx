import { useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router";
import { session } from "./lib/api";
import { useSelectedVersion, useUser } from "./lib/hooks";
import { Button, cx } from "./ui";

const FLEET = [
  ["/", "Overview"],
  ["/models", "Model registry"],
  ["/datasets", "Datasets"],
  ["/alerts", "Alerts"],
  ["/reports", "Reports"],
  ["/compare", "Compare versions"],
] as const;
const VERSION = [
  ["/performance", "Performance"],
  ["/drift", "Data drift"],
  ["/predictions", "Predictions"],
  ["/anomalies", "Anomalies"],
  ["/explain", "Explainability"],
] as const;

function toggleTheme() {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try {
    localStorage.setItem("modelpulse.theme", next);
  } catch {
    /* private mode: the choice lasts for this page only */
  }
}

export function Shell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const { user } = useUser();
  const { search } = useLocation();
  const { picked } = useSelectedVersion();
  const v = new URLSearchParams(search).get("v") ?? picked?.version.id;
  const link = (to: string, label: string, keep: boolean) => (
    <NavLink
      key={to}
      to={keep && v ? `${to}?v=${v}` : to}
      end={to === "/"}
      onClick={() => setOpen(false)}
      className={({ isActive }) =>
        cx(
          "block border-l-[3px] py-1.5 pl-4",
          isActive ? "border-ink bg-hover font-semibold" : "hover:bg-hover border-transparent",
        )
      }
    >
      {label}
    </NavLink>
  );
  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[14rem_1fr]">
      <a
        href="#main"
        className="bg-ink text-surface sr-only z-10 p-3 focus:not-sr-only focus:absolute"
      >
        Skip to content
      </a>
      <aside className="border-line bg-surface border-b lg:sticky lg:top-0 lg:flex lg:h-screen lg:flex-col lg:border-r lg:border-b-0">
        <div className="flex h-14 items-center justify-between pr-2 pl-[19px]">
          <span className="text-[17px] font-bold [font-stretch:118%]">ModelPulse</span>
          <Button
            variant="quiet"
            className="lg:hidden"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {open ? "Close menu" : "Menu"}
          </Button>
        </div>
        <nav
          aria-label="Main"
          className={cx("pb-4 lg:block lg:flex-1 lg:overflow-y-auto", !open && "hidden")}
        >
          {FLEET.map(([to, label]) => link(to, label, false))}
          <p className="border-line text-muted mt-3 truncate border-t pt-3 pr-3 pb-1 pl-[19px]">
            {picked ? `${picked.model.name} ${picked.version.version}` : "No model selected"}
          </p>
          {VERSION.map(([to, label]) => link(to, label, true))}
        </nav>
        <div className={cx("border-line border-t py-2 lg:block", !open && "hidden")}>
          {link("/settings", "Settings", false)}
          <p className="text-muted truncate px-[19px] pt-2" title={user?.email}>
            {user?.email}
          </p>
          <div className="flex pl-1.5">
            <Button variant="quiet" onClick={toggleTheme}>
              Switch theme
            </Button>
            <Button
              variant="quiet"
              onClick={() => {
                session.clear();
                window.dispatchEvent(new Event("modelpulse:signed-out"));
              }}
            >
              Sign out
            </Button>
          </div>
        </div>
      </aside>
      <main id="main" className="min-w-0 px-4 py-7 sm:px-8">
        <div className="mx-auto max-w-[1320px]">{children}</div>
      </main>
    </div>
  );
}
