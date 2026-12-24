import { RefreshCw } from "lucide-react";
import { useRef, useState } from "react";
import { useSaveScenario } from "@/api/queries";
import type { Scenario } from "@/api/types";
import { Button } from "@/components/ui/button";
import { useApp } from "@/state/appContext";
import { runAgain } from "./rerun";

/** Offered on a scenario that was saved on older data: simulates it again and saves the new run. */
export function RerunButton({
  scenario,
  onSaved,
}: {
  scenario: Scenario;
  onSaved: (saved: Scenario) => void;
}) {
  const { url } = useApp();
  const save = useSaveScenario(url.profile);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // A second click before the first is drawn must not save a second run.
  const running = useRef(false);

  const click = async () => {
    if (running.current) return;
    running.current = true;
    setError(null);
    setBusy(true);
    try {
      onSaved(await runAgain(scenario, save.mutateAsync));
    } catch (e) {
      setError(e instanceof Error ? e.message : "The scenario could not be run again.");
      running.current = false;
      setBusy(false);
    }
    // After a success the card is replaced by the one of the new run; until then the button stays
    // disabled, so that a late click cannot save a second run.
  };

  return (
    <div className="mt-3 space-y-1.5" data-print="hide">
      <Button aria-busy={busy} disabled={busy} onClick={() => void click()}>
        <RefreshCw aria-hidden className="size-4" />
        {busy ? "Running…" : "Run again on current data"}
      </Button>
      {error && (
        <p role="alert" className="text-sm text-negative">
          {error}
        </p>
      )}
    </div>
  );
}
