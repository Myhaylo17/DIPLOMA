import { useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { isOwnProfile } from "@/api/ownData";
import type { MetaSchema } from "@/api/types";
import { AccountPanel } from "@/features/auth/AccountPanel";
import { useAuthReturn } from "@/features/auth/address";
import { DatasetPanel } from "@/features/ingest/DatasetPanel";
import { cn } from "@/lib/utils";
import type { UrlState } from "@/state/urlState";
import { isAvailable, PAGE_LIST, type PageDef, ZONES } from "./pages";

interface SidebarProps {
  meta: MetaSchema | undefined;
  /** Every profile there is, also when the chosen one has no data. */
  profiles: MetaSchema["profiles"];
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

export function Sidebar({ meta, profiles, url }: SidebarProps) {
  const back = useAuthReturn(url);
  const { pathname } = useLocation();
  const navigate = useNavigate();
  /** Grows with every sign-out: the wizard and its messages start from nothing. */
  const [visit, setVisit] = useState(0);
  const startUpload = back.upload && visit === 0;

  const signOut = async () => {
    setVisit((n) => n + 1);
    // At once, so that no page is left that would ask about the workspace again.
    if (isOwnProfile(url.profile)) {
      await navigate({ pathname }, { replace: true, flushSync: true });
    }
  };

  return (
    <aside
      data-print="hide"
      className="sticky top-0 flex h-screen w-14 shrink-0 scroll-pb-16 flex-col overflow-y-auto bg-nav text-nav-text xl:w-60"
    >
      <p className="px-4 pt-5 pb-4 font-display text-base leading-tight font-semibold text-white max-xl:px-2 max-xl:text-center max-xl:text-xs">
        KPI Tree <span className="block max-xl:hidden">&amp; What-If Simulator</span>
      </p>

      <DatasetPanel
        key={visit}
        meta={meta}
        profiles={profiles}
        url={url}
        startUpload={startUpload}
        failure={startUpload ? back.error : null}
      />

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

      <AccountPanel failure={back.upload ? null : back.error} onSignOut={signOut} />
    </aside>
  );
}
