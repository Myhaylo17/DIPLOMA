/** Colour tokens for code that cannot read CSS variables (ECharts options). Mirrors index.css. */
export const color = {
  nav: "#14212e",
  canvas: "#f3f5f7",
  surface: "#ffffff",
  surfaceSunken: "#f8f9fb",
  line: "#dce2e8",
  lineStrong: "#7c8a98",
  ink: "#15202b",
  inkMuted: "#566472",
  accent: "#2456a6",
  accentTint: "#e8eff9",
  basePeriod: "#7c8a98",
  positive: "#00785a",
  positiveTint: "#e2f3ec",
  negative: "#b93a26",
  negativeTint: "#fbeae6",
  warning: "#8a5a00",
  warningTint: "#fff3d6",
  quarantine: "#6b4596",
  quarantineTint: "#f1eaf8",
  treeCanvas: "#f8fafc",
  treeDot: "#cbd5e1",
} as const;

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
