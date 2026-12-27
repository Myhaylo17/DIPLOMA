import { type ReactNode, useMemo, useState } from "react";
import type { OutcomeId } from "@/api/contract";
import { type Simulation, useSurfaceQuery } from "@/api/queries";
import type { SurfaceCell, SurfaceResponse } from "@/api/types";
import { Chart } from "@/components/chart/Chart";
import { ChartTable } from "@/components/ChartTable";
import type { Column } from "@/components/DataTable";
import { Notices } from "@/components/Notices";
import { Num } from "@/components/Num";
import { Panel } from "@/components/Panel";
import { EmptyState, QueryState } from "@/components/QueryState";
import { Select } from "@/components/Select";
import { Button } from "@/components/ui/button";
import { byUnit, exactPercent, number } from "@/lib/format";
import { metricLabel, useApp } from "@/state/appContext";
import type { Levers } from "@/state/urlState";
import {
  axisHeader,
  axisOptions,
  cellOfEvent,
  cellValue,
  encodeAxis,
  groupName,
  markerOf,
  namesOf,
  otherOutcome,
  outcomeOf,
  reading,
  resolveAxes,
  sameAxis,
  summarize,
  surfaceOption,
  surfaceRequest,
} from "./surface";
import { Swatch } from "./Swatch";

const list = new Intl.ListFormat("en", { style: "long", type: "conjunction" });

interface Row {
  cell: SurfaceCell;
  vx: number;
  vy: number;
}

function Legend({ scale, outcome }: { scale: string; outcome: string }) {
  const item = "inline-flex items-center gap-1.5";
  return (
    <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-ink-muted">
      <li className={item}>
        <span
          aria-hidden
          className="grid size-4 place-items-center rounded-xs border border-line bg-positive/55 text-[8px] text-ink"
        >
          ▲
        </span>
        Gain
      </li>
      <li className={item}>
        <span
          aria-hidden
          className="grid size-4 place-items-center rounded-xs border border-line bg-negative/55 text-[8px] text-ink"
        >
          ▼
        </span>
        Loss
      </li>
      <li className={item}>
        <span aria-hidden className="size-3.5 rounded-xs border border-line bg-sunken" />
        No change
      </li>
      <li>
        Depth shows the size of the change in {outcome}, up to {scale}
      </li>
      <li className={item}>
        <svg aria-hidden width="22" height="6" className="shrink-0">
          <line
            x1="0"
            y1="3"
            x2="22"
            y2="3"
            className="stroke-ink"
            strokeWidth="2"
            strokeDasharray="6 4"
          />
        </svg>
        Break-even: no change in {outcome}
      </li>
      <li className={item}>
        <Swatch hatch="diagonal" />
        Outside the changes seen, or reaction switched off: not counted
      </li>
      <li className={item}>
        <Swatch hatch="cross" />
        Reaction of demand not measured: not counted
      </li>
      <li className={item}>
        <svg aria-hidden width="14" height="14" className="shrink-0">
          <polygon points="7,0 14,7 7,14 0,7" className="fill-accent" />
        </svg>
        Where the sliders are now
      </li>
    </ul>
  );
}

/** The notice that belongs to the count of cells without a loss. */
const UNCHECKED = "no_observed_range";

function Chip({ label, value, swatch }: { label: string; value: string; swatch?: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-1 basis-36 flex-col rounded border border-line bg-sunken px-3 py-2">
      <dt className="flex items-center gap-1.5 text-xs text-ink-muted">
        {swatch}
        {label}
      </dt>
      <dd className="font-display text-lg leading-tight font-semibold tabular-nums">{value}</dd>
    </div>
  );
}

/** Three counts and, under them, only what the counts cannot say themselves. */
function Summary({ surface, outcome }: { surface: SurfaceResponse; outcome: OutcomeId }) {
  const { meta } = useApp();
  const s = summarize(surface);
  const output = metricLabel(meta, surface.output);
  const groups = surface.unidentified_groups.map((g) => groupName(meta, g));
  const note = [
    s.safe > 0
      ? `The counted cells show no loss in ${output} at the point estimate. That is not a probability: near the break-even line a loss is almost as likely as a gain.`
      : `No cell can be counted as free of a loss in ${output}.`,
    ...(s.looksFine > 0 ? [`${s.looksFine} more are hatched, so they are not counted.`] : []),
    ...(groups.length > 0
      ? [
          `The data do not show how demand of ${list.format(groups)} reacts to the price, so cells that change their price are not counted.`,
        ]
      : []),
    // Capacity, demand and cost are never checked against history: said next to the count.
    ...surface.notices.filter((n) => n.code === UNCHECKED).map((n) => n.message),
    ...(outcome === surface.output
      ? []
      : [`The map shows ${metricLabel(meta, outcome)}; the counts refer to ${output}.`]),
  ];
  const count = (n: number) => number(n, { digits: 0 });
  return (
    <div className="space-y-2">
      <dl data-testid="surface-chips" className="flex flex-wrap gap-1.5">
        <Chip label="No-loss cells" value={`${count(s.safe)} of ${count(s.total)}`} />
        <Chip label="Extrapolated" value={count(s.outside)} swatch={<Swatch hatch="diagonal" />} />
        <Chip label="Unmeasured" value={count(s.unmeasured)} swatch={<Swatch hatch="cross" />} />
      </dl>
      <p className="max-w-prose text-xs text-ink-muted">{note.join(" ")}</p>
    </div>
  );
}

interface BodyProps {
  surface: SurfaceResponse;
  outcome: OutcomeId;
  draft: Levers;
  onMove: (lever: string, key: string, value: number) => void;
  filters: Record<string, string[]>;
}

function Body({ surface, outcome: wanted, draft, onMove, filters }: BodyProps) {
  const { meta } = useApp();
  const [picked, setPicked] = useState<string | null>(null);
  const outcome = outcomeOf(surface, wanted);
  const names = useMemo(
    () => namesOf(meta, surface, (id) => metricLabel(meta, id)),
    [meta, surface],
  );
  const marker = useMemo(() => markerOf(surface, draft), [surface, draft]);
  const option = useMemo(
    () => surfaceOption({ surface, outcome, names, marker }),
    [surface, outcome, names, marker],
  );
  const scale = Math.max(0, ...surface.cells.map((c) => Math.abs(cellValue(c, outcome) ?? 0)));
  const label = names.outcome[outcome];
  const other = otherOutcome(outcome);

  const rows = useMemo<Row[]>(
    () =>
      surface.cells.flatMap((cell) => {
        const [vx, vy] = [surface.x.values[cell.ix]?.value, surface.y.values[cell.iy]?.value];
        return vx === undefined || vy === undefined ? [] : [{ cell, vx, vy }];
      }),
    [surface],
  );

  const set = (ix: number, iy: number) => {
    const [vx, vy] = [surface.x.values[ix]?.value, surface.y.values[iy]?.value];
    if (vx === undefined || vy === undefined) return;
    onMove(surface.x.lever, surface.x.key, vx);
    onMove(surface.y.lever, surface.y.key, vy);
    setPicked(
      `Levers set: ${names.x} ${exactPercent(vx, { signed: true })}, ${names.y} ${exactPercent(vy, { signed: true })}. The Monte Carlo runs for this point.`,
    );
  };

  const outcomeColumn = (id: OutcomeId): Column<Row> => ({
    id,
    header: `Change in ${names.outcome[id]}`,
    align: "right",
    sort: (r) => cellValue(r.cell, id),
    format: "money",
    render: (r) => {
      return <Num num={r.cell[id]} unit="money" compact direction="good-up" />;
    },
  });
  const columns: Column<Row>[] = [
    {
      id: "x",
      header: axisHeader(meta, surface.x),
      align: "right",
      sort: (r) => r.vx,
      format: "share",
      render: (r) => exactPercent(r.vx, { signed: true }),
    },
    {
      id: "y",
      header: axisHeader(meta, surface.y),
      align: "right",
      sort: (r) => r.vy,
      format: "share",
      render: (r) => exactPercent(r.vy, { signed: true }),
    },
    outcomeColumn(outcome),
    ...(surface.cells.some((c) => cellValue(c, other) !== null) ? [outcomeColumn(other)] : []),
    {
      id: "reading",
      header: "Reading",
      sort: (r) => reading(r.cell, names.outcome[surface.output]),
      value: (r) => reading(r.cell, names.outcome[surface.output]),
      render: (r) => reading(r.cell, names.outcome[surface.output]),
    },
    {
      id: "set",
      header: "Levers",
      render: (r) => (
        <Button
          aria-label={`Set levers: ${names.x} ${exactPercent(r.vx, { signed: true })}, ${names.y} ${exactPercent(r.vy, { signed: true })}`}
          onClick={() => {
            set(r.cell.ix, r.cell.iy);
          }}
        >
          Set levers
        </Button>
      ),
    },
  ];

  const outside = marker === null;
  return (
    <div className="space-y-3">
      <Summary surface={surface} outcome={outcome} />
      <Chart
        option={option}
        height={480}
        label={`Change in ${label} over ${names.x} and ${names.y}: green for a gain, red for a loss, hatched where it does not rest on the data`}
        onSelect={(event) => {
          const cell = cellOfEvent(event);
          if (cell) set(cell.ix, cell.iy);
        }}
      />
      <Legend
        scale={scale === 0 ? "0" : byUnit(scale, "money", { compact: true })}
        outcome={label}
      />
      <p className="max-w-prose text-xs text-ink-muted">
        A cell is a point estimate, not a forecast or a probability. Click a cell, or use{" "}
        <span className="font-medium">Set levers</span> in the table, to move both sliders there:
        the Monte Carlo then runs for that point, and the other levers stay as they are. The cards
        above show the median of that simulation, so they differ a little from the cell.
        {outside && " The sliders are outside this grid, so no diamond is shown."}
      </p>
      <p role="status" className="min-h-5 text-sm font-medium text-accent">
        {picked}
      </p>
      <ChartTable
        columns={columns}
        rows={rows}
        rowKey={(r) => `${r.cell.ix}.${r.cell.iy}`}
        caption={`Change in ${label} over ${names.x} and ${names.y}`}
        exportName="safe operating zone"
        exportScope={{
          filters,
          facts: [
            ["Axes", `${names.x}; ${names.y}`],
            ["Cells", "Point estimates against the baseline, not forecasts"],
          ],
        }}
      />
      <Notices
        notices={surface.notices.filter(
          (n) => !["point_estimate", "unidentified_elasticity", UNCHECKED].includes(n.code),
        )}
      />
    </div>
  );
}

interface SurfacePanelProps {
  data: Simulation;
  outcome: OutcomeId;
  draft: Levers;
  onMove: (lever: string, key: string, value: number) => void;
}

/** Where a pair of levers stops paying off (ADR-0022, F2). */
export function SurfacePanel({ data, outcome, draft, onMove }: SurfacePanelProps) {
  const { meta, url } = useApp();
  const filters = useMemo(() => url.filters ?? {}, [url.filters]);
  const options = useMemo(() => axisOptions(meta, filters), [meta, filters]);
  const axes = resolveAxes(options, url.get("map_x"), url.get("map_y"), data.elasticity);
  const request = useMemo(
    () => (axes ? surfaceRequest(data.request, axes[0], axes[1]) : null),
    [axes, data.request],
  );
  const query = useSurfaceQuery(url.profile, request);

  const choose = (which: 0 | 1) => (value: string) => {
    const picked = options.find((o) => encodeAxis(o) === value);
    if (!picked || !axes) return;
    // The axes must differ: choosing the other axis' lever swaps them.
    const next = sameAxis(picked, axes[1 - which] ?? picked)
      ? [axes[1], axes[0]]
      : which === 0
        ? [picked, axes[1]]
        : [axes[0], picked];
    url.patch({ map_x: encodeAxis(next[0] ?? picked), map_y: encodeAxis(next[1] ?? picked) });
  };
  const picker = (which: 0 | 1, label: string) =>
    axes && (
      <Select
        label={label}
        value={encodeAxis(axes[which])}
        options={options.map((o) => ({ value: encodeAxis(o), label: o.label }))}
        onChange={choose(which)}
      />
    );

  return (
    <Panel
      title="Safe Operating Zone"
      hint="Change against the baseline for two levers at once. The other levers of the scenario stay in force, so a cell is the scenario with these two levers set to its values."
      actions={
        <>
          {picker(0, "Horizontal")}
          {picker(1, "Vertical")}
        </>
      }
    >
      {axes === null ? (
        <EmptyState title="The map needs two levers">
          This profile offers fewer than two lever values to vary.
        </EmptyState>
      ) : (
        <QueryState
          query={query}
          height={560}
          empty={(s) => (s.cells.length === 0 ? <EmptyState title="The map has no cells" /> : null)}
        >
          {(surface) => (
            <Body
              surface={surface}
              outcome={outcome}
              draft={draft}
              onMove={onMove}
              filters={filters}
            />
          )}
        </QueryState>
      )}
    </Panel>
  );
}
