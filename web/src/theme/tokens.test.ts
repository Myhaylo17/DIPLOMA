import { readFileSync } from "node:fs";
import path from "node:path";
import { color } from "./tokens";

const css = readFileSync(path.resolve(import.meta.dirname, "../index.css"), "utf8");
const cssVar = (name: string) =>
  new RegExp(`--${name}:\\s*(#[0-9a-f]{6});`).exec(css)?.[1] ?? `--${name} missing`;

function luminance(hex: string): number {
  const [r = 0, g = 0, b = 0] = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a: string, b: string): number {
  const [hi = 0, lo = 0] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe("design tokens", () => {
  it.each(Object.entries(color))("%s equals its CSS variable", (name, hex) => {
    expect(cssVar(name.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`))).toBe(hex);
  });

  it.each([
    ["ink on canvas", color.ink, color.canvas],
    ["muted ink on canvas", color.inkMuted, color.canvas],
    ["muted ink on sunken", color.inkMuted, color.surfaceSunken],
    ["accent on surface", color.accent, color.surface],
    ["accent on tint", color.accent, color.accentTint],
    ["positive on tint", color.positive, color.positiveTint],
    ["negative on tint", color.negative, color.negativeTint],
    ["warning on tint", color.warning, color.warningTint],
    ["quarantine on tint", color.quarantine, color.quarantineTint],
    ["nav text", cssVar("nav-text"), color.nav],
    ["nav muted", cssVar("nav-muted"), color.nav],
  ])("%s meets WCAG AA (4.5:1)", (_name, a, b) => {
    expect(contrast(a, b)).toBeGreaterThanOrEqual(4.5);
  });
});
