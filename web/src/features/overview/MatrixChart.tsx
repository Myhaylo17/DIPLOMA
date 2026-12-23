import { useMemo } from "react";
import type { Matrix, MatrixPoint } from "@/api/types";
import { axisLabel, axisLine, axisName, splitLine } from "@/components/chart/axis";
import { Chart } from "@/components/chart/Chart";
import { tooltipHtml } from "@/components/chart/ChartTooltip";
import type { ChartOption, ScatterSeriesOption } from "@/components/chart/echarts";
import { byUnit, EMPTY, percent, segment } from "@/lib/format";
import { metricLabel, useApp } from "@/state/appContext";
import { color } from "@/theme/tokens";

interface Corner {
  high: { x: boolean; y: boolean };
  name: string;
}

/** Quadrant names by position, read from the points (the API names a point, not a corner). */
export function quadrantCorners(matrix: Matrix): Corner[] {
  const { x_threshold: tx, y_threshold: ty } = matrix;
  if (!tx || !ty) return [];
  const corners = new Map<string, Corner>();
  for (const p of matrix.points) {
    if (!p.quadrant || !p.x || !p.y || corners.has(p.quadrant)) continue;
    const high = { x: p.x.value >= tx.value, y: p.y.value >= ty.value };
    corners.set(p.quadrant, { high, name: p.quadrant });
  }
  return [...corners.values()];
}

/** Rounds outwards to a step so that bubbles do not touch the frame. */
function bounds(values: number[], step: number): [number, number] {
  return [
    Math.floor((Math.min(...values) - step / 3) / step) * step,
    Math.ceil((Math.max(...values) + step / 3) / step) * step,
  ];
}

export function MatrixChart({ matrix }: { matrix: Matrix }) {
  const { meta } = useApp();
  const option = useMemo<ChartOption>(() => {
    const unit = (id: string) => meta.kpis.find((k) => k.id === id)?.unit;
    const [xUnit, yUnit, sizeUnit] = [matrix.x_kpi, matrix.y_kpi, matrix.size_kpi].map(unit);
    const [xLabel = "", yLabel = "", sizeLabel = ""] = [
      matrix.x_kpi,
      matrix.y_kpi,
      matrix.size_kpi,
    ].map((id) => metricLabel(meta, id));
    const points = matrix.points.filter((p) => p.x && p.y);
    const [x0, x1] = bounds(
      points.map((p) => p.x?.value ?? 0),
      0.1,
    );
    const [y0, y1] = bounds(
      points.map((p) => p.y?.value ?? 0),
      0.1,
    );
    const [tx, ty] = [matrix.x_threshold?.value, matrix.y_threshold?.value];
    const maxShare = Math.max(...points.map((p) => p.size_share.value), 1e-9);
    const axis = (unitOf: string | undefined) => ({
      axisLabel: {
        ...axisLabel,
        formatter: (v: number) => byUnit(v, unitOf, { digits: 0 }),
      },
      splitLine: { show: false },
      axisLine,
    });

    const tooltip = (p: MatrixPoint) =>
      tooltipHtml({
        title: segment(p.segment),
        rows: [
          { label: xLabel, value: p.x ? byUnit(p.x.value, xUnit) : EMPTY },
          {
            label: yLabel,
            value: p.y ? byUnit(p.y.value, yUnit) : EMPTY,
            tone: p.y && p.y.value < 0 ? "negative" : undefined,
          },
          { label: sizeLabel, value: byUnit(p.size.value, sizeUnit) },
          { label: `Share of ${sizeLabel}`, value: percent(p.size_share.value) },
          { label: "Quadrant", value: p.quadrant ?? EMPTY },
        ],
        source: "gold table, comparison period P1",
        trust: "quadrants split at the medians of the shown segments, so they are relative",
      });

    const bubbles: ScatterSeriesOption = {
      type: "scatter",
      data: points.map((p) => {
        const loss = (p.y?.value ?? 0) < 0;
        return {
          value: [p.x?.value ?? 0, p.y?.value ?? 0],
          symbolSize: 8 + 26 * Math.sqrt(p.size_share.value / maxShare),
          itemStyle: { color: loss ? color.negative : color.accent },
          ...(p.y ? { explainKey: p.y.explain_key } : {}),
        };
      }),
      itemStyle: { opacity: 0.72, borderColor: color.surface, borderWidth: 1.5 },
      emphasis: { itemStyle: { opacity: 1 } },
      markLine: {
        silent: true,
        symbol: "none",
        animation: false,
        label: { show: false },
        data: [
          ...(tx === undefined
            ? []
            : [{ xAxis: tx, lineStyle: { color: color.lineStrong, type: "dashed" as const } }]),
          ...(ty === undefined
            ? []
            : [{ yAxis: ty, lineStyle: { color: color.lineStrong, type: "dashed" as const } }]),
          // Below this line a segment loses money: the cue next to the colour.
          ...(y0 < 0
            ? [
                {
                  yAxis: 0,
                  lineStyle: { ...splitLine.lineStyle, width: 2, type: "solid" as const },
                },
              ]
            : []),
        ],
      },
      markArea: {
        silent: true,
        animation: false,
        itemStyle: { color: "transparent" },
        data:
          tx === undefined || ty === undefined
            ? []
            : quadrantCorners(matrix).map(({ high, name }) => [
                {
                  name,
                  coord: [high.x ? tx : x0, high.y ? y1 : ty],
                  label: {
                    position:
                      `inside${high.y ? "Top" : "Bottom"}${high.x ? "Right" : "Left"}` as const,
                    color: color.inkMuted,
                    fontSize: 13,
                    fontWeight: 600 as const,
                  },
                },
                { coord: [high.x ? x1 : tx, high.y ? ty : y0] },
              ]),
      },
    };

    return {
      grid: { left: 56, right: 24, top: 16, bottom: 44 },
      xAxis: {
        type: "value",
        min: x0,
        max: x1,
        name: xLabel,
        nameLocation: "middle",
        nameGap: 28,
        nameTextStyle: axisName,
        ...axis(xUnit),
      },
      yAxis: {
        type: "value",
        min: y0,
        max: y1,
        name: yLabel,
        nameLocation: "middle",
        nameGap: 42,
        nameTextStyle: axisName,
        ...axis(yUnit),
      },
      tooltip: {
        trigger: "item",
        formatter: (params) => {
          const item = Array.isArray(params) ? params[0] : params;
          const p = points[item?.dataIndex ?? -1];
          return p ? tooltip(p) : "";
        },
      },
      series: [bubbles],
    };
  }, [matrix, meta]);

  return (
    <Chart
      option={option}
      height={320}
      label={`${metricLabel(meta, matrix.x_kpi)} against ${metricLabel(meta, matrix.y_kpi)} per segment`}
    />
  );
}
