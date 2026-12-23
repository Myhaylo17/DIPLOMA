import { Info } from "lucide-react";
import type { Notice } from "@/api/types";

/** Notices of a response, in the API's words. */
export function Notices({ notices }: { notices: Notice[] }) {
  if (notices.length === 0) return null;
  return (
    <ul className="space-y-1 text-xs text-ink-muted">
      {notices.map((n) => (
        <li key={`${n.code}-${n.message}`} className="flex gap-1.5">
          <Info aria-hidden className="mt-px size-3.5 shrink-0" />
          {n.message}
        </li>
      ))}
    </ul>
  );
}
