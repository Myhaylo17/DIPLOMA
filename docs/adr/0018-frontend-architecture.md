# ADR-0018: Frontend architecture: profile-driven UI, URL state, chart wrapper, design tokens

- Status: accepted
- Date: 2026-12-23
- Relates to: ADR-0005, ADR-0007, ADR-0017

## Context
KB §6 asks for a UI whose labels, filters, tree and levers come from the active profile, whose links reproduce the screen, and whose tooltips and numbers show how far they can be trusted. The master prompt fixes the stack (Vite, React, Tailwind, shadcn/ui, ECharts, React Flow, TanStack Query).

## Decision
- **Types.** `web/src/api/generated/schema.d.ts` is written by `make api-types` only. `api/types.ts` gives the schemas short names; no response type is declared by hand. CI regenerates the file and fails on a difference.
- **No domain strings.** `src/test/domainStrings.test.ts` parses every source file with the TypeScript compiler and compares string literals, template chunks and JSX text with the labels, ids and dimension values of the recorded `/meta/schema`. The only exempt file is `api/contract.ts`, which holds field names of the API contract. Canonical labels of KB §6.6 that contain a metric name are composed from the schema (`Expected Δ {label}`, `{x} vs {y}`, `Probability Δ {label} > 0`).
- **State.** Everything a shared link must reproduce is in the URL search params under the API's names: `profile`, `metric_id`, the four half-open dates, `filters`, `zero_mode`, `levers`, `elasticity`, `audit_id`, `batch_id`, `rule_code`. PIT Audit reads one period: `audit_from` and `audit_to`, or P1 of the pair when they are absent, so that auditing a year does not change the comparison on the other pages. There is no client-side store. The UI always sends resolved dates, so the period on screen is the period that was requested.
- **Requests.** One TanStack Query hook per endpoint; each passes the abort signal to `fetch`, so a superseded request is cancelled. What-If levers are debounced by 200 ms. Only a 503 is retried.
- **Numbers.** `<Num>` renders a `Num` as a button that opens the Explain drawer with its `explain_key` (URL-encoded). A value without a key is plain text and never looks clickable. Tables are one tab stop; arrow keys move between numbers. Marks of a chart react to the mouse only, so a chart whose values are not in a table on the page offers "Show as table".
- **Charts.** `components/chart/echarts.ts` is the only import of ECharts (tree-shaken, SVG renderer: sharp in print and screenshots). A lint rule forbids importing `echarts` directly. `<ChartTooltip>` is a heading and two to five aligned figures (A-040); a test counts them on every chart.
- **Design tokens.** CSS variables in `index.css`; `theme/tokens.ts` mirrors them for ECharts, and a test compares both lists and the WCAG AA contrast of every text pair. One accent colour. P0 is always grey, P1 always the accent. Positive and negative carry `▲ +` / `▼ −`. Amber is used only in badges and hatching, because it cannot be told from the negative red with a colour-vision deficiency.
- **Meaning of the number styles.** A double rule marks a figure that reconciles exactly (relative residual at most 1e-9); hatching marks a model estimate or an extrapolation.
- **Display names.** A dimension may name its values (`value_labels` in the profile, returned by `/meta/schema`). `state/appContext.ts` is the only place that turns an id into text: `valueLabel` for the screen, `valueWithId` for reports and search. Everything that leaves the UI (links, requests, explain keys) keeps ids.
- **Controls.** One `<Select>` (Radix listbox) replaces every native select; `<Segmented>` is a group of native radio buttons, so arrow keys choose in every browser; `<Hint>` is the only tooltip on a control and opens on hover and on focus. The texts of the quality rules come from `/quality/summary`.
- **Reports.** `lib/excel.ts` builds an `.xlsx` in the browser: origin of the numbers, frozen header with a filter, real numbers and dates with number formats. `exceljs` is imported on the first click and is a chunk of its own. A report of a stored experiment names its run and omits the filters on screen, which do not apply to it. Everything a report says comes from the exported answer (`useAnswer`), not from the filters on screen: export waits while a new answer loads, and the data version is the one of the answer.
- **KPI tree.** React Flow draws nodes and Bézier edges; the layout is ours (`treeLayout.ts`). The canvas is pinned to the light scheme, because React Flow follows the dark theme of the operating system otherwise.
- **Fixtures.** Unit tests run on responses recorded from the real API (`web/scripts/record-fixtures.mjs`), not on invented numbers.

## Consequences
- Positive: another profile needs no change in React code; a link reproduces a scenario, because the Monte Carlo seed comes from the lever values; the API contract and the UI cannot drift silently.
- Negative: fixtures must be recorded again when the API changes; ECharts and React Flow are the largest part of the bundle.

## Rejected alternatives
- A client store (Redux, Zustand): a second source of truth next to the URL.
- CSV export: no types, no origin of the numbers, and Excel guesses separators and encoding by locale.
- A report built by the API: a new endpoint and dependency for data the page already holds.
- Dark theme: not in the KB; every chart colour would need a second validated set.
- Canvas renderer: faster for large series, but the UI reads aggregates (at most a few hundred marks).
