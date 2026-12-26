/**
 * Records real API responses as test fixtures (src/test/fixtures/*.json).
 *
 * Usage: start the API on a copy of the demo run that has an older release (see
 * src/test/README.md), then `node scripts/record-fixtures.mjs`.
 * A filter keeps the files small; nothing in them is written by hand.
 */
import { writeFileSync } from "node:fs";
import path from "node:path";

const API = process.env.API_URL ?? "http://127.0.0.1:8000/api/v1";
const OUT = path.resolve(import.meta.dirname, "../src/test/fixtures");

async function call(route, init) {
  const response = await fetch(`${API}${route}`, init);
  return { status: response.status, body: await response.json() };
}

function save(name, body) {
  writeFileSync(path.join(OUT, `${name}.json`), `${JSON.stringify(body, null, 1)}\n`);
  console.log(name);
}

const { body: meta } = await call("/meta/schema");
// Two values of the first dimension, three of the second.
const filters = Object.fromEntries(
  meta.dimensions.map((d, i) => [d.id, d.values.slice(0, i === 0 ? 2 : 3)]),
);
const q = `filters=${encodeURIComponent(JSON.stringify(filters))}`;
const lever = meta.whatif.levers[0];
const last = meta.dimensions.find((d) => d.id === lever.by).values.at(-1);

save("meta", meta);
save("health", (await call("/health")).body);
save("overview", (await call(`/overview?${q}`)).body);
const decomposition = (await call(`/decomposition?${q}`)).body;
save("decomposition", decomposition);
const total = meta.metrics.find((m) => m.kind === "sum").id;
save("decomposition_sum", (await call(`/decomposition?metric_id=${total}&${q}`)).body);
save("bridge", (await call(`/decomposition/bridge?metric_id=${total}&${q}`)).body);
save("compare", (await call(`/decomposition/compare?${q}`)).body);
save("pit", (await call(`/audit/pit?${q}&top=100`)).body);
// The other two kinds of audit, over the whole history so that versions differ.
const { first_month, months_end } = meta.data_span;
const history = `period_from=${first_month}&period_to=${months_end}`;
for (const id of meta.audits.slice(1).map((a) => a.id)) {
  save(`pit_${id}`, (await call(`/audit/pit?audit_id=${id}&${q}&${history}&top=100`)).body);
}
save("release_diff", (await call(`/audit/release-diff?${q}`)).body);
save("quality", (await call("/quality/summary")).body);
save("quarantine", (await call("/quality/quarantine?limit=5")).body);
save("benchmarks", (await call("/benchmarks")).body);
save("lineage", (await call("/lineage")).body);
const table = (await call("/lineage")).body.nodes.find((n) => n.layer === "silver").id;
save("lineage_impact", (await call(`/lineage?impact=${table}`)).body);
const post = (route, body) =>
  call(route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
const { body: simulate } = await post("/whatif/simulate", {
  levers: { [lever.id]: { [last]: 0.18 } },
  use_elasticity: true,
});
save("simulate", simulate);
// One goal seek per kind of answer: request and response, for the lever values that lead there.
const bar = (unmeasured) =>
  simulate.tornado.find((r) => r.lever === lever.id && r.unmeasured === unmeasured);
const goal = async (row, target, more = {}) => {
  const request = { lever: row.lever, key: row.key, ...target, ...more };
  return { request, response: (await post("/whatif/goal-seek", request)).body };
};
const measured = bar(false);
const free = meta.whatif.levers.find((l) => l.by === null);
save("goal_seek", {
  solved: await goal(measured, { target_delta_pct: 0.005 }),
  extrapolated: await goal(measured, { target_delta_pct: 0.01 }),
  unreachable: await goal(measured, { target_delta_pct: 0.5 }),
  unmeasured: await goal(bar(true), { target_delta_pct: 0.005 }),
  unsupported: await goal(measured, { target_delta_pct: 0.005 }, { metric: total }),
  elasticity_off: await goal(measured, { target_delta_pct: 0.01 }, { use_elasticity: false }),
  no_effect: await goal({ lever: free.id, key: "*" }, { target_delta_pct: 0.005 }),
});
const { body: blast } = await call("/lineage/blast-radius");
save("blast", blast);
// The rule that holds back the largest amount that would count.
const phantom = (rule) => rule.phantom?.value ?? 0;
const rule = [...blast.rules].sort((a, b) => phantom(b) - phantom(a))[0].code;
save("blast_selected", (await call(`/lineage/blast-radius?rules=${rule}`)).body);
save("concentration", (await call(`/decomposition/concentration?${q}`)).body);
save("backtest", (await call("/whatif/backtest")).body);
const axis = (kind, position) => {
  const found = meta.whatif.levers.find((l) => l.kind === kind);
  const values = meta.dimensions.find((d) => d.id === found.by)?.values ?? ["*"];
  return { lever: found.id, key: values[position] };
};
save(
  "surface",
  (await post("/whatif/surface", { x: axis("price", 1), y: axis("capacity", 0) })).body,
);
const key = decomposition.steps[0].value.explain_key;
save("explain", (await call(`/lineage/explain/${encodeURIComponent(key)}`)).body);
save("error", (await call("/overview?period_from=2025-01-01")).body);
