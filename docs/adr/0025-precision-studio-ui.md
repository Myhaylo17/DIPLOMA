# ADR-0025: Precision Studio look, highlight outside React state, titles in words on the page

- Status: accepted (requested by the human on 2026-12-27)
- Date: 2026-12-27
- Relates to: ADR-0018 (frontend architecture), KB §6

## Context
The human asked for one visual system over all pages and for the end of a visible flicker of the KPI tree. The audit of 2026-12-24 left five frontend findings open (A2-03, A4-01, A4-03, A5-07, A5-09). The backend and the published data had to stay as they are.

## Decision
1. **One palette, by tokens.** Colours, shadows and radii live in `web/src/index.css` and `theme/tokens.ts`; no component names a hex value. Related cards stand in a tray (`components/Tray.tsx`).
2. **The highlighted factor is not React state of the page.** It lives in a small store (`features/decomposition/highlight.ts`) and each node subscribes to its own state. A hover may change paint only: no border width, padding, scale or font weight. Node sizes are given to React Flow in advance.
3. **Titles of the Explain drawer are written on the page.** `explain/title.ts` turns the address of a number into words from the labels of `/meta/schema` and from the record the number stands in. The API and its explain keys do not change.
4. **The drawer shows the verdict first.** Title, value, trust badge, substituted values and notes are open; formula, SQL and lineage are one click below.
5. **What changes the view is in the link.** `outcome` (What-If, Backtest) and `conc_zoom` (treemap). The zoom names the factor and the segment, not the position of the tile, so on other data it leads to the total and not to a neighbour.

## Why the tree flickered
Every hover rebuilt all node objects. React Flow measured them again and set `visibility: hidden` on the whole tree for a frame. The boxes returned to the same place, so a comparison of bounding boxes does not see it: `e2e/visual_qa.spec.ts` also counts hidden nodes and rebuilt elements.

## Consequences
- A new kind of explain key needs a rule in `title.ts`; `title.test.ts` runs over every key of the recorded answers and fails on a raw address.
- The seen range of a price slider appears after the lever has moved: the API gives it for moved levers only.
- The data version left the page header and stands in the footer.

## Rejected
- **Titles from the API.** Cleaner, but it changes the backend, which was out of bounds, and the API does not hold the label of a group in every answer.
- **Debounced React state for the hover.** Fewer flickers, not none, and a slower highlight.
