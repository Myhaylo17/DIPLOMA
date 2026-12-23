import { color } from "@/theme/tokens";

/** Recessive axis styling shared by every chart. */
export const axisLabel = { color: color.inkMuted, fontSize: 12 } as const;
export const splitLine = { lineStyle: { color: color.line, width: 1 } } as const;
export const axisLine = { lineStyle: { color: color.lineStrong, width: 1 } } as const;
export const axisName = { color: color.inkMuted, fontSize: 12 } as const;

export const crosshair = {
  type: "line",
  lineStyle: { color: color.lineStrong, type: "dashed", width: 1 },
} as const;
