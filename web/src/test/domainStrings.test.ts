/**
 * The core promise of the UI (KB §1.1): the domain lives in the profile, not in React code.
 *
 * Every string literal, template chunk and JSX text of `src/` is compared with the names the API
 * returned for the pilot profile: labels (whole phrase) and ids or dimension values (exact text).
 */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import ts from "typescript";
import { fixtures } from "./api";

const SRC = path.resolve(import.meta.dirname, "..");
/** Field names of the API contract (not of the domain) that code must spell as strings. */
const CONTRACT_FILE = "api/contract.ts";

const { meta, overview, quality } = fixtures;
const labels = new Set([
  ...meta.dimensions.map((d) => d.label),
  ...meta.metrics.map((m) => m.label),
  ...meta.factors.map((f) => f.label),
  ...meta.kpis.map((k) => k.label),
  ...(meta.whatif?.levers ?? []).map((l) => l.label),
  ...meta.audits.map((a) => a.label),
  // Display names of values: a city in React code is as much of a leak as its id.
  ...meta.dimensions.flatMap((d) => Object.values(d.value_labels)),
  // The plain-language texts of the rules come from the API as well.
  ...quality.rules.flatMap((r) => [r.name, r.title, r.checks, r.risk, r.action]),
  ...(overview.matrix?.points ?? []).flatMap((p) => (p.quadrant ? [p.quadrant] : [])),
]);
const exact = new Set([
  ...meta.dimensions.flatMap((d) => [d.id, ...d.values]),
  ...meta.metrics.map((m) => m.id),
  ...meta.factors.map((f) => f.id),
  ...meta.kpis.map((k) => k.id),
  ...meta.audits.map((a) => a.id),
]);
const values = meta.dimensions.flatMap((d) => d.values);

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const phrase = new RegExp(
  `(?<![\\p{L}\\p{N}_])(${[...labels, ...values].map(escape).join("|")})(?![\\p{L}\\p{N}_])`,
  "u",
);

export function domainStrings(fileName: string, code: string): string[] {
  const found: string[] = [];
  const source = ts.createSourceFile(fileName, code, ts.ScriptTarget.Latest, true);
  const visit = (node: ts.Node): void => {
    if (ts.isImportDeclaration(node) || ts.isTypeNode(node)) return;
    if (
      ts.isStringLiteralLike(node) ||
      ts.isJsxText(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddle(node) ||
      ts.isTemplateTail(node)
    ) {
      const text = node.text.trim();
      if (exact.has(text) || phrase.test(text)) {
        const { line } = source.getLineAndCharacterOfPosition(node.getStart());
        found.push(`${fileName}:${line + 1} "${text}"`);
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    const rel = path.relative(SRC, full).replaceAll("\\", "/");
    if (entry.isDirectory()) return ["test", "api/generated"].includes(rel) ? [] : sources(full);
    return /\.tsx?$/.test(rel) && !/\.test\.tsx?$/.test(rel) && rel !== CONTRACT_FILE ? [rel] : [];
  });
}

describe("no domain strings in React code", () => {
  const files = sources(SRC);

  it("checks the real sources against the real profile", () => {
    expect(files).toContain("shell/AppShell.tsx");
    expect(labels.size).toBeGreaterThan(15);
    expect(values.length).toBeGreaterThan(5);
  });

  it.each(files)("%s", (file) => {
    expect(domainStrings(file, readFileSync(path.join(SRC, file), "utf8"))).toEqual([]);
  });

  it("would catch labels, ids and values", () => {
    const [value = ""] = values;
    const [label = ""] = labels;
    const code = `const a = "${value}"; const b = <p>By ${label} now</p>; const c = \`\${a} ${label}\`;`;
    expect(domainStrings("probe.tsx", code)).toHaveLength(3);
    expect(
      domainStrings("probe.tsx", `const className = "x"; obj.${meta.default_metric};`),
    ).toEqual([]);
  });
});
