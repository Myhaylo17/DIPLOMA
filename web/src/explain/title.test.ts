import type { ExplainResponse, MetaSchema } from "@/api/types";
import { fixtures } from "@/test/api";
import { humanInput, humanInputs, humanTitle, isEstimate, recordsOf } from "./title";

const { meta } = fixtures;
type Data = Pick<ExplainResponse, "kind" | "node" | "title">;

/** Every number of every recorded answer: its key and the answer it stands in. */
function numbers(answer: unknown, found = new Set<string>()): Set<string> {
  if (Array.isArray(answer)) for (const item of answer) numbers(item, found);
  else if (typeof answer === "object" && answer !== null) {
    for (const [name, value] of Object.entries(answer)) {
      if (name === "explain_key" && typeof value === "string") found.add(value);
      else numbers(value, found);
    }
  }
  return found;
}

/** The API titles a number by its address for these kinds (audit A2-03). */
const RAW: Record<string, string> = {
  whatif: "What-If",
  goal: "Goal seek",
  surface: "Operating zone",
  backtest: "Backtest",
  blast: "Blast radius",
  dq: "Data quality",
  pit: "Audit",
  overview: "Overview",
  compare: "Method",
};
const raw = (key: string): Data => {
  const kind = key.split(":")[0] ?? "";
  const node = decodeURIComponent(key.split(":n=").at(-1) ?? "");
  return { kind, node, title: `${RAW[kind] ?? kind}: ${node.replace(/^m\.\w+\./, "")}` };
};
/** An address: words joined by dots or underscores, or a bare list index. */
const ADDRESS = /[a-z0-9]+[._][a-z0-9_.]*[a-z]|[a-z]\.\d|\bu_cap\b|undefined|NaN/;

const answers = Object.entries(fixtures).filter(([name]) => name !== "explain");

describe("titles in words", () => {
  it.each(answers)("names every number of the answer: %s", (_name, answer) => {
    const kinds = new Set<string>();
    for (const key of numbers(answer)) {
      const data = raw(key);
      if (!(data.kind in RAW) || data.node.startsWith("mat.")) continue;
      kinds.add(data.kind);
      for (const records of [recordsOf(answer, key), []]) {
        const title = humanTitle(data, meta, records);
        // A table is called by its name on every page; everything else has to be words.
        expect(title.replace(/^Table \w+/, "Table"), key).not.toMatch(ADDRESS);
        expect(title, key).not.toContain(data.node.includes(".") ? data.node : "~");
        expect(title.charAt(0), key).toMatch(/[A-ZΔ0-9]/u);
      }
    }
    expect(kinds.size).toBeLessThan(4);
  });

  const of = (answer: unknown, node: RegExp): [Data, Record<string, unknown>[]] => {
    const key = [...numbers(answer)].find((k) => node.test(k.split(":n=").at(-1) ?? "")) ?? "";
    return [raw(key), recordsOf(answer, key)];
  };

  it("takes the group, the month and the lever from the record around the number", () => {
    const { simulate, backtest, surface } = fixtures;
    const group = simulate.elasticity[0]?.group ?? "?";
    expect(humanTitle(...withMeta(of(simulate, /^elasticity\.0\.ci_low$/)))).toBe(
      `Elasticity of ${group}, 95% interval, lower bound`,
    );
    expect(humanTitle(...withMeta(of(simulate, /^fan\.\w+\.0\.level\.0\.5$/)))).toMatch(
      /, [A-Z][a-z]{2} \d{4}: median$/,
    );
    const first = simulate.tornado[0];
    expect(humanTitle(...withMeta(of(simulate, /^tornado\.0\.\w+_low$/)))).toContain(
      `${(first?.lever_label ?? "?").replace(/\s*Δ$/, "")} lowered alone`,
    );
    expect(humanTitle(...withMeta(of(backtest, /\.month\.\d{4}-01\.low$/)))).toMatch(
      /Jan \d{4}: 90% interval, lower bound$/,
    );
    expect(humanTitle(...withMeta(of(surface, /^cell\.0\.0\./)))).toMatch(/ at .+%, .+%$/);
  });

  it("still says what the number is when the page no longer has the answer", () => {
    const data = { kind: "whatif", node: "elasticity.1.estimate", title: "What-If: elasticity" };
    expect(humanTitle(data, meta)).toBe("Elasticity of group 2");
    expect(humanTitle(data)).toBe("Elasticity of group 2");
  });

  it("keeps the titles the API already writes in words, with dates as the pages show them", () => {
    const { kind, node, title } = fixtures.explain;
    expect(humanTitle({ kind, node, title }, meta)).toBe(title);
    expect(
      humanTitle(
        { kind: "bridge", node: "total.base", title: "X in 2024-12-01..2025-01-01" },
        meta,
      ),
    ).toBe("X in Dec 2024");
    const factor = meta.factors[0];
    expect(
      humanTitle(
        {
          kind: "decomp",
          node: `seg.0.fx.${factor?.id ?? ""}`,
          title: `A: fx.${factor?.id ?? ""}`,
        },
        meta,
      ),
    ).toBe(`A: effect of ${factor?.label ?? ""}`);
  });

  it("names the inputs that come as ids, and leaves the others", () => {
    const lever = meta.whatif?.levers.find((l) => l.by);
    const value = meta.dimensions.find((d) => d.id === lever?.by)?.values[0] ?? "";
    expect(humanInput("u_cap", meta)).not.toContain("_");
    expect(humanInput(`Replayed ${lever?.id ?? ""}:${value}`, meta)).toContain(
      (lever?.label ?? "?").replace(/\s*Δ$/, ""),
    );
    expect(humanInput("Elasticity on", meta)).toBe("Elasticity on");
    expect(humanInput("Seed", meta)).toBe("Seed");
  });

  it("splits the levers into one value each", () => {
    const [lever] = meta.whatif?.levers ?? [];
    const name = (lever?.label ?? "?").replace(/\s*Δ$/, "");
    const levers = JSON.stringify({ [lever?.id ?? ""]: { A: 0.05, B: -0.1 } });
    expect(humanInputs([{ label: "Levers", value: levers }], meta)).toEqual([
      { label: `${name} A`, value: "+5%" },
      { label: `${name} B`, value: "−10%" },
    ]);
    expect(humanInputs([{ label: "Levers", value: "{}" }], meta)[0]?.value).toBe("none moved");
  });

  it("calls a number of the model an estimate, and what the model was given a figure", () => {
    expect(isEstimate({ kind: "whatif", node: "a.median" })).toBe(true);
    expect(isEstimate({ kind: "whatif", node: "a.baseline" })).toBe(false);
    expect(isEstimate({ kind: "whatif", node: "extrap.0.low" })).toBe(false);
    expect(isEstimate({ kind: "backtest", node: "a.actual" })).toBe(false);
    expect(isEstimate({ kind: "decomp", node: "step.a" })).toBe(false);
  });
});

function withMeta([data, records]: [Data, Record<string, unknown>[]]): [
  Data,
  MetaSchema,
  Record<string, unknown>[],
] {
  return [data, meta, records];
}
