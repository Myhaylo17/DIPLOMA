import { Lock } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { useApp } from "@/state/appContext";
import { capabilityNote, isAvailable, PAGE_LIST, type PageDef } from "./pages";

/** A page the profile cannot offer: the reason, as the profile states it, and where to go. */
export function CapabilityGate({ page }: { page: PageDef }) {
  const { meta } = useApp();
  const { search } = useLocation();
  const open = PAGE_LIST.filter((p) => isAvailable(p, meta));
  return (
    <section
      aria-label="Not available"
      className="max-w-3xl rounded-card border border-line bg-surface shadow-card p-6"
    >
      <h2 className="flex items-center gap-2 font-display text-base font-semibold">
        <Lock aria-hidden className="size-4 text-ink-muted" />
        {page.label} is not available for {meta.profile.label}
      </h2>
      <p className="mt-2 max-w-prose">
        {capabilityNote(page, meta) ?? "This profile has no data for this page."}
      </p>
      <h3 className="mt-5 text-xs font-semibold text-ink-muted">Available for this profile</h3>
      <ul className="mt-2 grid gap-2 sm:grid-cols-2">
        {open.map((p) => (
          <li key={p.path}>
            <Link
              to={{ pathname: p.path, search }}
              className="flex h-full items-start gap-2 rounded border border-line p-3 text-sm hover:border-accent hover:bg-accent-tint"
            >
              <p.icon aria-hidden className="mt-0.5 size-4 shrink-0 text-accent" />
              <span>
                <span className="font-medium">{p.label}</span>
                <span className="mt-0.5 block text-xs text-ink-muted">{p.shows}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
