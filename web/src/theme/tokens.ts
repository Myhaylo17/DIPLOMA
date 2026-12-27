/** Colour tokens for code that cannot read CSS variables (ECharts options). Mirrors index.css. */
export const color = {
  nav: "#0a101d",
  canvas: "#f6f8fa",
  surface: "#ffffff",
  surfaceSunken: "#f0f3f7",
  line: "#e2e8f0",
  lineStrong: "#64748b",
  ink: "#0f172a",
  inkMuted: "#475569",
  accent: "#3730a3",
  accentHover: "#2e268a",
  accentTint: "#eef2ff",
  basePeriod: "#64748b",
  positive: "#065f46",
  positiveTint: "#ecfdf5",
  negative: "#9f1239",
  negativeTint: "#fff1f2",
  warning: "#92400e",
  warningTint: "#fef3c7",
  quarantine: "#5b21b6",
  quarantineTint: "#f5f3ff",
  treeCanvas: "#f8fafc",
  treeDot: "#cbd5e1",
} as const;

/** The channels of a token, for fills that are mixed or fade out. */
export function rgb(hex: string): [number, number, number] {
  const at = (i: number) => parseInt(hex.slice(i, i + 2), 16);
  return [at(1), at(3), at(5)];
}

export const alpha = (hex: string, opacity: number) => `rgba(${rgb(hex).join(", ")}, ${opacity})`;

/**
 * Identity of a series, in fixed order (never by rank): blue, orange, aqua, yellow, magenta, green,
 * violet. Checked for colour-vision deficiency between neighbours; three of them are below 3:1 on
 * white, so a chart that uses them also has a legend and a table.
 */
export const seriesColors = [
  "#257de0",
  "#f47230",
  "#00b894",
  "#f2a600",
  "#ee7fac",
  "#008a17",
  "#6a4ce2",
] as const;

export const font = {
  sans: '"IBM Plex Sans", system-ui, sans-serif',
  mono: '"IBM Plex Mono", ui-monospace, monospace',
} as const;
