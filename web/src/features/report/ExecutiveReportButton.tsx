import { useQueryClient } from "@tanstack/react-query";
import { CircleAlert, FileSpreadsheet } from "lucide-react";
import { useId, useRef, useState } from "react";
import type { DecompositionQuery } from "@/api/types";
import { Button } from "@/components/ui/button";
import { downloadSheets } from "@/lib/excel";
import { currencySymbol } from "@/lib/format";
import { useReport } from "@/shell/useReport";
import { useApp } from "@/state/appContext";
import { checkVersions, fetchAnswers, ReportError } from "./answers";
import { buildSheets } from "./sheets";

const TITLE = "Executive Report";

type State = { status: "idle" } | { status: "busy" } | { status: "failed"; message: string };

/**
 * Builds the workbook of the current scope when it is pressed, from answers that name one data
 * version; otherwise it builds nothing and says why.
 */
export function ExecutiveReportButton() {
  const { meta, scope, url } = useApp();
  const client = useQueryClient();
  const report = useReport();
  const [state, setState] = useState<State>({ status: "idle" });
  // A second press before the state is drawn must not start a second build.
  const running = useRef(false);
  const errorId = useId();

  const run = async (fresh: boolean) => {
    if (running.current) return;
    running.current = true;
    setState({ status: "busy" });
    // Money is written with the sign of the profile on screen, which may change while this waits.
    const currency = currencySymbol();
    const sameCurrency = () => {
      if (currencySymbol() === currency) return;
      throw new ReportError("The profile changed while the report was being built. Try again.");
    };
    try {
      const zeroMode = url.zeroMode as DecompositionQuery["zero_mode"];
      const answers = await fetchAnswers(
        client,
        {
          profile: url.profile,
          overview: scope,
          decomposition: { ...scope, ...(zeroMode ? { zero_mode: zeroMode } : {}) },
          whatif: meta.capabilities.whatif,
        },
        fresh,
      );
      const version = checkVersions(answers);
      sameCurrency();
      const sheets = buildSheets({
        meta,
        answers,
        version,
        filters: url.filters,
        exportedAt: new Date(),
      });
      await downloadSheets(TITLE, sheets, report(TITLE, TITLE).fileName, sameCurrency);
      setState({ status: "idle" });
    } catch (error) {
      setState({
        status: "failed",
        message: error instanceof Error ? error.message : "The report could not be built.",
      });
    } finally {
      running.current = false;
    }
  };

  const busy = state.status === "busy";
  return (
    <div className="flex flex-col items-end gap-2" data-print="hide">
      <Button
        variant="default"
        aria-busy={busy}
        aria-describedby={state.status === "failed" ? errorId : undefined}
        disabled={busy}
        onClick={() => void run(false)}
      >
        <FileSpreadsheet aria-hidden className="size-4" />
        {busy ? "Building report…" : "Download Executive Report"}
      </Button>
      {state.status === "failed" && (
        <div
          id={errorId}
          role="alert"
          className="flex max-w-xl items-start gap-2 rounded border border-negative/30 bg-negative-tint p-3 text-sm"
        >
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-negative" />
          <div className="space-y-2">
            <p>{state.message}</p>
            <Button
              onClick={() => {
                void run(true);
              }}
            >
              Try again
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
