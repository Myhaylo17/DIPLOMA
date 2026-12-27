import type { ECElementEvent } from "echarts/core";
import { useEffect, useRef } from "react";
import { useExplain } from "@/explain/context";
import { color, font } from "@/theme/tokens";
import { cn } from "@/lib/utils";
import { type ChartInstance, type ChartOption, echarts } from "./echarts";

export interface ChartProps {
  option: ChartOption;
  /** What the chart shows, in words; the numbers are also in a table on the same page. */
  label: string;
  height: number;
  className?: string;
  onHover?: (event: ECElementEvent | null) => void;
  /** Overrides the default click, which explains the number of the mark (`explainKey`). */
  onSelect?: (event: ECElementEvent) => void;
  /** Range picked with the brush, as first and last category index. */
  onBrush?: (first: number, last: number) => void;
  brushActive?: boolean;
  /** Data index of the first series to highlight; -1 highlights nothing. */
  highlight?: number;
}

const reducedMotion = () =>
  typeof window.matchMedia === "function" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const BASE: ChartOption = {
  textStyle: { fontFamily: font.sans, fontSize: 12, color: color.ink },
  animationDuration: 200,
  animationDurationUpdate: 200,
};

const TOOLTIP = {
  confine: true,
  padding: 0,
  borderWidth: 0,
  backgroundColor: "transparent",
  extraCssText: "box-shadow:none;z-index:40;pointer-events:none;",
} as const;

/** Reads the `explainKey` a series attached to its data item. */
export function explainKeyOf(event: ECElementEvent): string | null {
  const data: unknown = event.data;
  if (typeof data === "object" && data !== null && "explainKey" in data) {
    return typeof data.explainKey === "string" ? data.explainKey : null;
  }
  return null;
}

/** Thin typed wrapper around ECharts: lifecycle, resize, theme, events and "click to explain". */
export function Chart({
  option,
  label,
  height,
  className,
  onHover,
  onSelect,
  onBrush,
  brushActive = false,
  highlight = -1,
}: ChartProps) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<ChartInstance | null>(null);
  const explain = useExplain();
  const handlers = useRef({ onHover, onSelect, onBrush, explain });

  useEffect(() => {
    handlers.current = { onHover, onSelect, onBrush, explain };
  });

  useEffect(() => {
    if (!host.current) return;
    const instance = echarts.init(host.current, null, { renderer: "svg" });
    chart.current = instance;
    instance.on("click", (event) => {
      const h = handlers.current;
      if (h.onSelect) {
        h.onSelect(event);
        return;
      }
      const key = explainKeyOf(event);
      if (key) h.explain(key);
    });
    instance.on("mouseover", (event) => handlers.current.onHover?.(event));
    instance.on("mouseout", () => handlers.current.onHover?.(null));
    instance.on("brushEnd", (event) => {
      const areas = (event as { areas?: { coordRange?: unknown }[] }).areas;
      const range = areas?.[0]?.coordRange;
      if (Array.isArray(range) && typeof range[0] === "number" && typeof range[1] === "number") {
        handlers.current.onBrush?.(Math.max(0, range[0]), range[1]);
        instance.dispatchAction({ type: "brush", areas: [] });
      }
    });
    const observer = new ResizeObserver(() => {
      instance.resize();
    });
    observer.observe(host.current);
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const { tooltip, ...rest } = option;
    chart.current?.setOption(
      {
        ...BASE,
        animation: !reducedMotion(),
        ...rest,
        ...(tooltip && !Array.isArray(tooltip) ? { tooltip: { ...TOOLTIP, ...tooltip } } : {}),
      },
      { notMerge: true },
    );
  }, [option]);

  useEffect(() => {
    chart.current?.dispatchAction({
      type: "takeGlobalCursor",
      key: "brush",
      brushOption: brushActive ? { brushType: "lineX", brushMode: "single" } : { brushType: false },
    });
  }, [brushActive, option]);

  useEffect(() => {
    chart.current?.dispatchAction({ type: "downplay", seriesIndex: 0 });
    if (highlight >= 0) {
      chart.current?.dispatchAction({ type: "highlight", seriesIndex: 0, dataIndex: highlight });
    }
  }, [highlight, option]);

  return (
    <div
      ref={host}
      role="img"
      aria-label={label}
      data-chart
      className={cn("w-full", className)}
      style={{ height }}
    />
  );
}
