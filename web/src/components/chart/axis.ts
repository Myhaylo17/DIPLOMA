import { alpha, color } from "@/theme/tokens";

/** Recessive axis styling shared by every chart. */
export const axisLabel = { color: color.inkMuted, fontSize: 12 } as const;
export const splitLine = { lineStyle: { color: color.line, width: 1 } } as const;
export const axisLine = { lineStyle: { color: color.lineStrong, width: 1 } } as const;
export const axisName = { color: color.inkMuted, fontSize: 12 } as const;

/** Weight of a trend line, and the light fill that fades out under it. */
export const TREND_WIDTH = 1.5;
export const fade = (hex: string, opacity = 0.1) => ({
  color: {
    type: "linear" as const,
    x: 0,
    y: 0,
    x2: 0,
    y2: 1,
    colorStops: [
      { offset: 0, color: alpha(hex, opacity) },
      { offset: 1, color: alpha(hex, 0) },
    ],
  },
  // `scale: true` cuts the axis: the fill goes to the bottom of the plot, not to a hidden zero.
  origin: "start" as const,
});

export const crosshair = {
  type: "line",
  lineStyle: { color: color.lineStrong, type: "dashed", width: 1 },
} as const;
