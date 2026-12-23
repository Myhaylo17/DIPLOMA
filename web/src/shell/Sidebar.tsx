import { NavLink, useLocation } from "react-router-dom";
import type { HealthResponse, MetaSchema } from "@/api/types";
import { cn } from "@/lib/utils";
import type { UrlState } from "@/state/urlState";
import { isAvailable, PAGE_LIST, type PageDef, ZONES } from "./pages";

interface SidebarProps {
  meta: MetaSchema | undefined;
  health: HealthResponse | undefined;
  url: UrlState;
}

function NavItem({ page, enabled }: { page: PageDef; enabled: boolean }) {
  const { search } = useLocation();
  const Icon = page.icon;
  const base = "flex items-center gap-3 border-l-2 px-3 py-2 text-sm max-xl:justify-center xl:px-4";
  const label = <span className="max-xl:sr-only">{page.label}</span>;
  if (!enabled) {
    return (
      <span
        aria-disabled
        title={`${page.label}: not available for this profile`}
        className={cn(base, "border-transparent text-nav-muted")}
      >
        <Icon aria-hidden className="size-4.5 shrink-0" />
        <span className="max-xl:sr-only">
          {page.label}
          <span className="block text-xs">Not available for this profile</span>
        </span>
      </span>
    );
  }
  return (
    <NavLink
      to={{ pathname: page.path, search }}
      end={page.path === "/"}
      title={page.label}
      className={({ isActive }) =>
        cn(
          base,
          "focus-visible:outline-nav-active",
          isActive
            ? "border-nav-active bg-nav-raised font-medium text-white"
            : "border-transparent text-nav-text hover:bg-nav-raised",
        )
      }
    >
      <Icon aria-hidden className="size-4.5 shrink-0" />
      {label}
    </NavLink>
  );
}

export function Sidebar({ meta, health, url }: SidebarProps) {
  const profiles = meta?.profiles ?? [];
  return (
    <aside
      data-print="hide"
      className="sticky top-0 flex h-screen w-14 shrink-0 flex-col overflow-y-auto bg-nav text-nav-text xl:w-60"
    >
      <p className="px-4 pt-5 pb-4 font-display text-base leading-tight font-semibold text-white max-xl:px-2 max-xl:text-center max-xl:text-xs">
        KPI Tree <span className="block max-xl:hidden">&amp; What-If Simulator</span>
      </p>

      <div className="mb-3 border-y border-nav-raised px-4 py-3 max-xl:hidden">
        <label htmlFor="profile" className="mb-1 block text-xs text-nav-muted">
          Profile
        </label>
        <select
          id="profile"
          className="w-full rounded border border-nav-muted/50 bg-nav-raised px-2 py-1.5 text-sm text-white focus-visible:outline-nav-active"
          value={meta?.profile.id ?? ""}
          onChange={(event) => {
            // Another profile has other metrics, dimensions and dates: start from its defaults.
            url.patch({
              profile: event.target.value,
              metric_id: undefined,
              filters: undefined,
              levers: undefined,
              base_from: undefined,
              base_to: undefined,
              period_from: undefined,
              period_to: undefined,
              audit_from: undefined,
              audit_to: undefined,
              zero_mode: undefined,
              elasticity: undefined,
              batch_id: undefined,
              rule_code: undefined,
              audit_id: undefined,
            });
          }}
        >
          {profiles.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
        {meta && (
          <p className="mt-2 inline-block rounded-sm border border-nav-muted/50 px-1.5 py-0.5 text-xs">
            {meta.profile.data_label}
          </p>
        )}
      </div>

      <nav aria-label="Pages" className="flex-1">
        {ZONES.map((zone) => (
          <div key={zone.id} className="mb-4">
            <p className="px-4 pb-1 text-xs text-nav-muted max-xl:sr-only">{zone.label}</p>
            {PAGE_LIST.filter((p) => p.zone === zone.id).map((page) => (
              <NavItem key={page.path} page={page} enabled={isAvailable(page, meta)} />
            ))}
          </div>
        ))}
      </nav>

      {health?.data["run_id"] && (
        <p className="px-4 py-3 font-mono text-xs break-all text-nav-muted max-xl:hidden">
          {health.data["run_id"]}
        </p>
      )}
    </aside>
  );
}
