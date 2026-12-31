import { TriangleAlert } from "lucide-react";
import { Link } from "react-router-dom";
import type { OutcomeId } from "@/api/contract";
import { useBacktestQuery } from "@/api/queries";
import { Num } from "@/components/Num";
import { period } from "@/lib/format";
import { PAGES } from "@/shell/pages";
import { metricLabel, useApp } from "@/state/appContext";

/** Above this error a forecast is marked: the target that the knowledge base sets for WAPE (E4). */
export const WAPE_TARGET = 0.15;

/**
 * How far the same model missed in a past period, next to what it says about the next one. The
 * interval of a card covers the uncertainty of the model, not that it is wrong. Silent without a
 * backtest: a history that is too short is explained on the page of the backtest.
 */
export function BacktestNote({ outcome }: { outcome: OutcomeId }) {
  const { meta, url } = useApp();
  // The same question as on the page of the backtest, so that both share one answer.
  const { data, isPlaceholderData } = useBacktestQuery({
    ...(url.filtersText ? { filters: url.filtersText } : {}),
    ...(url.profile ? { profile: url.profile } : {}),
  });
  const wape = data?.status === "ok" ? data.result?.[outcome]?.wape : null;
  if (!data?.horizon || !wape || isPlaceholderData) return null;
  const label = metricLabel(meta, outcome);
  const high = wape.value > WAPE_TARGET;
  const search = new URLSearchParams({
    ...(url.profile ? { profile: url.profile } : {}),
    ...(url.filtersText ? { filters: url.filtersText } : {}),
  }).toString();
  return (
    <p
      role="note"
      aria-label="Backtest error"
      className={
        high
          ? "flex items-start gap-2 rounded-card border border-warning/40 bg-warning-tint px-4 py-3 text-sm text-warning"
          : "text-xs text-ink-muted"
      }
    >
      {high && <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />}
      <span>
        <span className={high ? "font-medium" : undefined}>
          Backtest: the monthly forecast of {label} missed by{" "}
          <Num num={wape} unit="share" label={`Backtest error (WAPE) of ${label}`} /> over{" "}
          {period(data.horizon.start, data.horizon.end)}.
        </span>{" "}
        {high && "Do not plan on the exact amount. "}
        <Link
          to={{ pathname: PAGES.backtest.path, search }}
          className="underline underline-offset-2"
        >
          See the backtest
        </Link>
      </span>
    </p>
  );
}
