import { ChevronRight, Focus } from "lucide-react";
import { useState } from "react";
import type { DecompositionResponse, SegmentRow } from "@/api/types";
import { type Column, DataTable } from "@/components/DataTable";
import { Num } from "@/components/Num";
import { Segmented } from "@/components/Segmented";
import { Button } from "@/components/ui/button";
import type { CellFormat } from "@/lib/excel";
import {
  dimensionLabel,
  isStructureFactor,
  metricDirection,
  sharedFactors,
  useApp,
  valueLabel,
  valueWithId,
} from "@/state/appContext";
import { encodeFilters } from "@/state/urlState";

type Row = Pick<SegmentRow, "key" | "base" | "comparison" | "change" | "effects" | "entry_exit">;

/** One picked value per level, in the order of the path: `[dimension, value]`. */
export type Path = [dimension: string, value: string][];

/**
 * Rows of the level below `path`: the values of dimension `next` for an empty path, otherwise the
 * segments that match every picked value.
 */
export function rowsAt(data: DecompositionResponse, next: string, path: Path): Row[] {
  if (path.length === 0) {
    const breakdown = data.by_dimension.find((d) => d.dimension === next);
    return (breakdown?.rows ?? []).map((r) => ({ ...r, key: { [next]: r.value } }));
  }
  return data.segments.filter((s) => path.every(([dim, value]) => s.key[dim] === value));
}

const isSame = (a: Row["key"], b: Row["key"]) => Object.keys(b).every((dim) => a[dim] === b[dim]);

/**
 * Contributions along the dimensions of the profile (`segment_by`), as many levels as it has. Every
 * row comes from the same decomposition, so the effects of a level add up to the level above.
 */
export function BreakdownTable({
  data,
  marked,
  zeroModeLabel,
}: {
  data: DecompositionResponse;
  /** The segment a link points at: the table opens on its level and marks its row. */
  marked: Record<string, string> | null;
  zeroModeLabel: string | undefined;
}) {
  const { meta, url } = useApp();
  const [root, setRoot] = useState(meta.segment_by[0] ?? "");
  const target = data.segments.find(
    (s) => marked && meta.segment_by.every((dim) => s.key[dim] === marked[dim]),
  );
  const [path, setPath] = useState<Path>(() =>
    // One level above the segment, where its neighbours stand next to it.
    target ? meta.segment_by.slice(0, -1).map((dim) => [dim, target.key[dim] ?? ""]) : [],
  );

  const order = [root, ...meta.segment_by.filter((d) => d !== root)];
  const next = order[path.length];
  const rows = rowsAt(data, root, path);
  const top = metricDirection(meta, data.metric_id);

  const format = data.unit as CellFormat;
  const shown = path.length === 0 ? [root] : order;
  const columns: Column<Row>[] = [
    ...shown.map((dim) => ({
      id: dim,
      header: dimensionLabel(meta, dim),
      sort: (r: Row) => valueLabel(meta, dim, r.key[dim] ?? ""),
      value: (r: Row) => valueWithId(meta, dim, r.key[dim] ?? ""),
      render: (r: Row) => {
        const value = r.key[dim] ?? "";
        const text = valueLabel(meta, dim, value);
        // The next dimension of the path is the one to drill into.
        if (dim !== next) return text;
        return (
          <button
            type="button"
            className="inline-flex items-center gap-1 rounded-xs font-medium text-accent hover:underline"
            onClick={() => {
              setPath([...path, [dim, value]]);
            }}
          >
            {text}
            <ChevronRight aria-hidden className="size-3.5" />
          </button>
        );
      },
    })),
    {
      id: "change",
      header: "Change",
      align: "right",
      sort: (r) => r.change.value,
      format,
      render: (r) => <Num num={r.change} unit={data.unit} digits={0} direction={top} />,
    },
    ...data.steps
      .filter((s) => s.kind === "factor" || s.value.value !== 0)
      .map((step) => {
        const pick = (r: Row) => (step.kind === "factor" ? r.effects[step.id] : r.entry_exit);
        return {
          id: step.id,
          header: step.label,
          align: "right" as const,
          sort: (r: Row) => pick(r)?.value ?? null,
          format,
          render: (r: Row) => (
            <Num
              num={pick(r)}
              unit={data.unit}
              digits={0}
              direction={isStructureFactor(meta, step.id) ? "neutral" : top}
            />
          ),
        };
      }),
  ];

  const shared = sharedFactors(
    meta,
    data.steps.map((s) => s.id),
  );
  const crumbs = [
    { label: `All: ${dimensionLabel(meta, root)}`, path: [] as Path },
    ...path.map(([dim, value], i) => ({
      label: valueLabel(meta, dim, value),
      path: path.slice(0, i + 1),
    })),
  ];

  const table = (
    <DataTable
      key={JSON.stringify([root, path])}
      columns={columns}
      rows={rows}
      rowKey={(r) => JSON.stringify(r.key)}
      caption={`Effects on ${data.metric_label} by segment`}
      exportName="contributions"
      exportScope={{
        facts: [
          ...(path.length > 0
            ? [
                [
                  "Drill-down",
                  path.map(([dim, value]) => valueWithId(meta, dim, value)).join(" › "),
                ] as [string, string],
              ]
            : []),
          ...(shared.length > 0
            ? [["One value for the whole selection", shared.join(", ")] as [string, string]]
            : []),
          ...(zeroModeLabel ? [["Zero segments", zeroModeLabel] as [string, string]] : []),
        ],
      }}
      initialSort={{ id: "change", desc: false }}
      isMarked={(r) => target !== undefined && isSame(r.key, target.key)}
      revealMarked
      toolbar={
        <>
          {meta.segment_by.length > 1 && (
            <Segmented
              label="Break down by"
              value={root}
              options={meta.segment_by.map((d) => ({ value: d, label: dimensionLabel(meta, d) }))}
              onChange={(dim) => {
                setRoot(dim);
                setPath([]);
              }}
            />
          )}
          <nav aria-label="Drill-down">
            <ol className="flex items-center gap-1">
              {crumbs.map((c, i) => (
                <li key={c.path.length} className="flex items-center gap-1">
                  {i > 0 && <ChevronRight aria-hidden className="size-3.5 text-ink-muted" />}
                  {i === crumbs.length - 1 ? (
                    <span aria-current="location" className="font-medium">
                      {c.label}
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="rounded-xs text-accent hover:underline"
                      onClick={() => {
                        setPath(c.path);
                      }}
                    >
                      {c.label}
                    </button>
                  )}
                </li>
              ))}
            </ol>
          </nav>
          {path.length > 0 && (
            <Button
              title="Applies the selection as a filter and decomposes it as a whole of its own"
              onClick={() => {
                const picked = Object.fromEntries(path.map(([dim, value]) => [dim, [value]]));
                url.patch({ filters: encodeFilters({ ...url.filters, ...picked }) });
              }}
            >
              <Focus aria-hidden className="size-4" /> Decompose this alone
            </Button>
          )}
        </>
      }
    />
  );
  return (
    <>
      {table}
      {shared.length > 0 && data.segments.length > 1 && (
        <p className="mt-2 text-xs text-ink-muted" data-testid="shared-factors">
          {shared.join(", ")}: one value for the whole selection. The effect in a row follows the
          size of the row and does not show where the value changed.
        </p>
      )}
    </>
  );
}
