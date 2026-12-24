import { RefreshCw, X } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";

/**
 * Says that the numbers on screen have just been replaced: a database was published while the tab
 * was open. The queries are refreshed by the client (`followVersion`); this only explains the jump.
 */
export function DataUpdated({ version }: { version: string }) {
  const [acknowledged, setAcknowledged] = useState(version);
  return (
    // The region exists before its text does, so that screen readers announce it.
    <div role="status" aria-label="Data update" data-print="hide">
      {version !== acknowledged && (
        <div className="flex items-center gap-3 border-b border-accent/30 bg-accent-tint px-6 py-2 text-sm">
          <RefreshCw aria-hidden className="size-4 shrink-0 text-accent" />
          <p className="min-w-0 flex-1">
            New data were published. Every number on this page now comes from version{" "}
            <span className="font-mono text-xs">{version}</span>.
          </p>
          <Button
            variant="ghost"
            size="icon"
            aria-label="Dismiss"
            onClick={() => {
              setAcknowledged(version);
            }}
          >
            <X aria-hidden className="size-4" />
          </Button>
        </div>
      )}
    </div>
  );
}
