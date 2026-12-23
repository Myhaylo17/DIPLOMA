import type { DecompositionResponse, Matrix, MatrixPoint, SegmentRow } from "@/api/types";
import { Badge } from "@/components/Badge";
import { type Column, DataTable } from "@/components/DataTable";
import { Num } from "@/components/Num";
import type { CellFormat } from "@/lib/excel";
import {
  dimensionLabel,
  metricDirection,
  metricLabel,
  useApp,
  valueLabel,
  valueWithId,
} from "@/state/appContext";

interface Row {
  key: Record<string, string>;
  change: SegmentRow;
  point: MatrixPoint | undefined;
}

const idOf = (key: Record<string, string>) => JSON.stringify(Object.entries(key).sort());

export function SegmentTable({
  decomposition,
  matrix,
}: {
  decomposition: DecompositionResponse;
  matrix: Matrix | null;
}) {
  const { meta } = useApp();
  const points = new Map((matrix?.points ?? []).map((p) => [idOf(p.segment), p]));
  const rows: Row[] = decomposition.segments.map((s) => ({
    key: s.key,
    change: s,
    point: points.get(idOf(s.key)),
  }));
  const amount = decomposition.unit as CellFormat;
  const unit = (id: string) => meta.kpis.find((k) => k.id === id)?.unit;

  const columns: Column<Row>[] = [
    ...meta.segment_by.map((dim) => ({
      id: dim,
      header: dimensionLabel(meta, dim),
      render: (r: Row) => valueLabel(meta, dim, r.key[dim] ?? ""),
      sort: (r: Row) => valueLabel(meta, dim, r.key[dim] ?? ""),
      value: (r: Row) => valueWithId(meta, dim, r.key[dim] ?? ""),
    })),
    {
      id: "p0",
      header: `${decomposition.metric_label} P0`,
      align: "right",
      render: (r) => <Num num={r.change.base} unit={decomposition.unit} digits={0} />,
      sort: (r) => r.change.base.value,
      format: amount,
    },
    {
      id: "p1",
      header: `${decomposition.metric_label} P1`,
      align: "right",
      render: (r) => <Num num={r.change.comparison} unit={decomposition.unit} digits={0} />,
      sort: (r) => r.change.comparison.value,
      format: amount,
    },
    {
      id: "change",
      header: "Change",
      align: "right",
      render: (r) => (
        <Num
          num={r.change.change}
          unit={decomposition.unit}
          digits={0}
          direction={metricDirection(meta, decomposition.metric_id)}
        />
      ),
      sort: (r) => r.change.change.value,
      format: amount,
    },
    ...(matrix
      ? (
          [
            ["x", matrix.x_kpi],
            ["y", matrix.y_kpi],
          ] as const
        ).map(([axis, kpi]) => ({
          id: axis,
          header: metricLabel(meta, kpi),
          align: "right" as const,
          render: (r: Row) => (
            <Num
              num={r.point?.[axis]}
              unit={unit(kpi)}
              className={(r.point?.[axis]?.value ?? 0) < 0 ? "text-negative" : ""}
            />
          ),
          sort: (r: Row) => r.point?.[axis]?.value ?? null,
          format: (unit(kpi) ?? "number") as CellFormat,
        }))
      : []),
    ...(matrix
      ? [
          {
            id: "quadrant",
            header: "Quadrant",
            render: (r: Row) => (r.point?.quadrant ? <Badge>{r.point.quadrant}</Badge> : null),
            sort: (r: Row) => r.point?.quadrant ?? null,
          },
        ]
      : []),
  ];

  return (
    <DataTable
      columns={columns}
      rows={rows}
      rowKey={(r) => idOf(r.key)}
      caption={`Segments: ${decomposition.metric_label}`}
      exportName="segments"
      initialSort={{ id: "change", desc: false }}
    />
  );
}
