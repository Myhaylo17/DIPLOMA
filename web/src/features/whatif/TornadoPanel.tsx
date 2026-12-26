import { useMemo, useState } from "react";
import type { OutcomeId } from "@/api/contract";
import type { Simulation } from "@/api/queries";
import { Badge } from "@/components/Badge";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import type { Column } from "@/components/DataTable";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { Button } from "@/components/ui/button";
import { percent } from "@/lib/format";
import { useApp, valueWithId } from "@/state/appContext";
import {
  leverName,
  MARK,
  TORNADO_ROW,
  type TornadoBar,
  tornadoBars,
  tornadoOption,
} from "./charts";
import { keyLabel } from "./LeverPanel";
import { VERDICTS } from "./RobustnessPanel";
import { Swatch } from "./Swatch";

const TOP = 10;
const UNMEASURED = VERDICTS.unmeasured.label;

interface TornadoPanelProps {
  data: Simulation;
  selected: OutcomeId;
  label: string;
  step: number;
  /** Whether demand follows the price, for the report. */
  reaction: [string, string];
}

/** The effect of each lever alone, the strongest first. */
export function TornadoPanel({ data, selected, label, step, reaction }: TornadoPanelProps) {
  const [all, setAll] = useState(false);
  const { meta } = useApp();
  const bars = useMemo(
    () => tornadoBars(data, selected, (lever, key) => keyLabel(meta, lever, key)),
    [data, selected, meta],
  );
  const shown = useMemo(() => (all ? bars : bars.slice(0, TOP)), [all, bars]);
  const option = useMemo(
    () => tornadoOption(shown, step, label, bars.length),
    [shown, step, label, bars.length],
  );
  const marked = bars.some((b) => b.row.unmeasured);
  const stepText = percent(step, { digits: 0 });
  const side = (id: "low" | "high", header: string): Column<TornadoBar> => ({
    id,
    header,
    align: "right",
    sort: (b) => b[id].value,
    format: "money",
    render: (b) => <Num num={b[id]} unit="money" compact direction="neutral" />,
  });
  const columns: Column<TornadoBar>[] = [
    {
      id: "lever",
      header: "Lever",
      sort: (b) => b.name,
      value: (b) => leverName(b.row, keyLabel(meta, b.row.lever, b.row.key, valueWithId)),
      render: (b) => b.name,
    },
    side("low", `Lever −${stepText}`),
    side("high", `Lever +${stepText}`),
    // The mark of the chart in words. An empty cell only says that the API marks nothing here.
    ...(marked
      ? [
          {
            id: "caution",
            header: "Caution",
            value: (b: TornadoBar) =>
              b.row.unmeasured ? [UNMEASURED, b.row.notice].filter(Boolean).join(". ") : "",
            render: (b: TornadoBar) =>
              b.row.unmeasured && (
                <span className="inline-flex flex-wrap items-center gap-2">
                  <Badge tone="warning">{UNMEASURED}</Badge>
                  <span className="text-xs text-ink-muted">{b.row.notice}</span>
                </span>
              ),
          },
        ]
      : []),
  ];
  return (
    <Panel
      title={`Tornado Chart (±${stepText})`}
      hint={`Δ ${label} when one lever moves by ${stepText} from the baseline and the others stay. Colours show the direction of the lever, not good or bad.`}
      actions={
        bars.length > TOP && (
          <Button
            aria-expanded={all}
            onClick={() => {
              setAll(!all);
            }}
          >
            {all ? `Show top ${TOP}` : `Show all ${bars.length}`}
          </Button>
        )
      }
    >
      <Chart
        option={option}
        height={shown.length * TORNADO_ROW + 44}
        label={`Effect of each lever on ${label}, the strongest first${marked ? `. Hatched and marked ${MARK}: ${UNMEASURED.toLowerCase()}` : ""}`}
      />
      {shown.some((b) => b.row.unmeasured) && (
        <p className="mt-2 flex items-start gap-1.5 text-xs text-ink-muted">
          <Swatch hatch="cross" />
          <span>
            {MARK} The data do not show this reaction: the length of a hatched bar is only a point
            estimate. The table names the reason.
          </span>
        </p>
      )}
      <ChartTable
        columns={columns}
        rows={bars}
        rowKey={(b) => b.name}
        caption={`Effect of each lever on ${label}`}
        exportName={`tornado ${label}`}
        exportScope={{
          filters: data.request.filters ?? {},
          facts: [["Starting point", "Baseline, one lever at a time"], reaction],
        }}
      />
    </Panel>
  );
}
