# ADR-0022: Blast radius, operating zone, concentration, scenario backtest

- Status: accepted (scope approved by the human on 2026-12-24 in the request for this sprint)
- Date: 2026-12-24, amended the same day (last section)
- Amends: ADR-0020 (work before Phase 8). Relates to: ADR-0015, ADR-0016, ADR-0017, ADR-0021, A-009, A-022, A-025

## Context
Four views are missing: what a disabled quality rule would let through, where a combination of two levers stops paying off, whether a change is local or general, and whether the What-If model would have predicted a known period.
Invariants: `analytic.duckdb` is read-only, no ETL, table or `content_hash` change; no domain strings in `web/src` or `engine/`; every indicator is a `Num` whose key recomputes it; no request value in SQL text. No view searches for lever values: the solver of ADR-0020 (F4b) stays after E4.

## Common rules
| Feature | Operation | Explain handler | Key parameters |
|---|---|---|---|
| F1 | `GET /lineage/blast-radius`, `lineage_blast_radius`, tag `lineage` | `blast`: `explain_blast` | `p`, `r` |
| F2 | `POST /whatif/surface`, `whatif_surface`, tag `whatif` | `surface`: `explain_surface` | `p`, `q`, `s`, `x`, `y` |
| F3 | `GET /decomposition/concentration`, `decomposition_concentration`, tag `decomposition` | `conc`: `explain_concentration` | `p`, `m`, `b`, `c`, `zm`, `d`, `f` |
| F4 | `GET /whatif/backtest`, `whatif_backtest`, tag `whatif` | `backtest`: `explain_backtest` | `p`, `h`, `f` |

- Handlers have the signature `(ctx: Ctx, params: Mapping[str, str], node: str) -> Explanation`, rebuild the response and look the node up with `collect_nums`; an unknown node is 404 `unknown_node`, bad parameters 422 `invalid_explain_key`.
- `Num | None`: `None` means undefined, never zero. Every caveat is a `NoticeOut`; the page selects by `code` and shows `message`.
- F2 and F4 without the capability: 422 `capability_disabled`, as in `run_whatif`. F1 and F3 work on every profile.
- New exemptions in `test_api_openapi.py`: `SurfaceRequest.size`, `SurfaceCellOut.ix`, `SurfaceCellOut.iy`. Everything else numeric is a `Num`. Operations: 16 become 20.

## F1: DQ blast radius
**Meaning.** The selected error rules fail open: the rows they quarantined pass the gate. The amount is a *phantom* value that would enter the KPI, never lost revenue.
```python
class CountedDef(_Strict):  # metrics/models.py
    """Payload values that make a record count in the KPI (a cancelled one earns nothing)."""

    field: Identifier
    values: list[Annotated[str, StringConstraints(min_length=1)]] = Field(min_length=1)


class ImpactDef(_Strict):
    """What a leaked row would change: `measure` by its amount, `moves` by an unknown size."""

    measure: Identifier
    moves: list[Identifier] = []
    counted: CountedDef | None = None  # None: every row counts


# QualityDef gains: impact: ImpactDef | None = None
```
```yaml
impact: {measure: revenue, moves: [rented_days, variable_costs], counted: {field: status, values: [completed]}}                    # car_rental
impact: {measure: revenue, moves: [rented_days, bookings_count, cancelled_count], counted: {field: is_canceled, values: ["0"]}}  # hotel_bookings
```
- **Validation at load:** `counted.field` is in the payload (same check as ADR-0021 A); `measure` and `moves` are in `source.measures`, distinct, `measure` not in `moves`; the registry unit of `measure` is `money` (checked in `Catalog`).
- **Without `impact`:** rows, health and lineage work; `rows_counted`, `rows_valued`, `rows_unvalued` and `phantom` are `None`; every node downstream of the gate is `reached`, because nothing can be ruled out; notice `no_impact_block`. Without `quality`, `carried` is `None` too and only `quarantine_by_rule` runs.

**Query** `blast_by_rule` in `queries/blast.sql`: one row per rule over all batches; selecting and summing (as `Decimal`) is done in Python, so the text never depends on the request. It is `quarantine_value` of ADR-0021 (same `{quantity}` template and buckets) without the batch filter, with `counted` in `typed`:
```sql
CAST($counted_path AS VARCHAR) IS NULL OR coalesce(list_contains(CAST($counted_values AS VARCHAR[]),
  trim(json_extract_string(payload, CAST($counted_path AS VARCHAR)))), FALSE) AS counted
-- final SELECT per rule_code:
--   count(*) AS rows, count(*) FILTER (WHERE counted) AS rows_counted,
--   count(*) FILTER (WHERE counted AND bucket = 'valued') AS rows_valued,
--   sum(amount * quantity) FILTER (WHERE bucket = 'valued') AS carried,
--   sum(amount * quantity) FILTER (WHERE counted AND bucket = 'valued') AS phantom
```
- `rows_unvalued = rows_counted - rows_valued` (other currency or no usable amount). `phantom` is 0 when `rows_counted` is 0, and `None` when rows count but none can be valued. `carried` equals `materiality` of Data Quality.
- **Metrics.** With `M = {measure} ∪ moves`: `unaffected` if `Catalog.measures_of(metric)` does not meet `M`; `direct` if it is a product metric whose registry measure is `measure`; `partial` if it is a sum metric with such a term (value = sign x phantom, the moved costs are not estimated); otherwise `reached`. A `direct` or `partial` metric becomes `reached` while `phantom` is `None`.
- **Nodes.** `origin`: the gate. `quantified`: `quarantine_records` (rows -n); direct successors of the gate in layer `silver` (rows +n); the source's daily and monthly tables (value = phantom) and metrics `direct` or `partial`, when `phantom` is not `None`. `reached`: any other node in `graph.downstream(GATE)` except `unaffected` metrics. `unaffected`: the rest. `fact_bookings` stays `reached`: its rows need a tariff that rows of some rules do not have.
- **Edges.** `affected` when the source is the gate or an affected node and the target is affected. `rows` repeats the target's `Num` on edges from the gate, `value` on edges from a source table to a metric; otherwise `None`.
- **KPI base** = signed sum of the metric over all months of the monthly table (`segment_measures_query`, no filter); `share = value / |base|`.
- **Health** from `quality_summary(con, None, rules)`: `open = 1 - (quarantined - n) / rows_in`.

```python
class BlastRuleOut(BaseModel):  # api/routes/blast.py
    """An error rule with the rows it holds back."""

    code: str
    title: str
    rows: Num
    rows_counted: Num | None
    rows_valued: Num | None
    rows_unvalued: Num | None
    carried: Num | None
    phantom: Num | None


class BlastTotalsOut(BaseModel):
    """The selected rules together."""

    rows: Num
    rows_counted: Num | None
    rows_valued: Num | None
    rows_unvalued: Num | None
    carried: Num | None
    phantom: Num | None


class BlastHealthOut(BaseModel):
    """Health Score now and with the selected rules off; the second one looks better."""

    now: Num | None
    open: Num | None
    change: Num | None
    sla: Num


class BlastNodeOut(BaseModel):
    """A lineage node; `id` is that of `GET /lineage`."""

    id: str
    label: str
    layer: str
    status: Literal["origin", "quantified", "reached", "unaffected"]
    rows: Num | None
    value: Num | None
    partial: bool
    reason: str


class BlastEdgeOut(BaseModel):
    """A lineage edge, in the order of `GET /lineage`."""

    source: str
    target: str
    affected: bool
    rows: Num | None
    value: Num | None


class BlastMetricOut(BaseModel):
    """A metric of the profile over all complete months."""

    id: str
    label: str
    unit: str
    effect: Literal["direct", "partial", "reached", "unaffected"]
    base: Num
    value: Num | None
    share: Num | None
    reason: str


class BlastOut(BaseModel):
    """Impact of the selected rules."""

    totals: BlastTotalsOut
    health: BlastHealthOut
    nodes: list[BlastNodeOut]
    edges: list[BlastEdgeOut]
    metrics: list[BlastMetricOut]


class BlastResponse(BaseModel):
    """Catalogue of the error rules and, with a selection, what they hold back."""

    profile: str
    data_version: str
    measure: str | None
    measure_label: str | None
    rules: list[BlastRuleOut]  # every error rule in Catalog.error_rule_order, also with 0 rows
    selected: list[str]  # same order, without repeats
    blast: BlastOut | None  # None without a selection
    notices: list[NoticeOut]


def get_blast_radius(
    ctx: CtxDep, rules: Annotated[list[str] | None, Query()] = None
) -> BlastResponse: ...
```
- A code that is not an error rule of the profile: 422 `unknown_rule`, `details: {"rules": [...]}`.
- **Keys.** `r` = selected codes joined by `,` in rule order, left out when empty. The catalogue uses a maker without `r`, so its keys do not change with the selection. Nodes: `rule.<code>.<field>`, `total.<field>`, `health.{now,open,change,sla}`, `node.<lineage id>.{rows,value}`, `metric.<id>.{base,value,share}`. Units: `rows*` `count`; `carried`, `phantom`, `value` `money`; `base` the metric's unit; `health.change` `points`; other `health.*` and `share` `share`.
- **Formulas:** `phantom = Σ {amount} x ({quantities}) over the quarantined rows of the selected rules with {field} in {values}, in {currency}`; `open = 1 - (rows_quarantined - rows of the selected rules) / rows_in`.
- **Notices** (with a selection): `first_rule_only` "A row is stored under the first rule it failed and later rules are not run again, so the amount is an upper bound for the rows it values."; `gate_only` "Only the gate is modelled: leaked rows could make other rows fail, and later checks could stop the publication."; `not_prorated` "The value of a record is not spread by day, and some records may lie outside the complete months, so the share is indicative."; `duplicates_as_written` "Duplicates and implausible amounts count as written."; `score_looks_better` "With a rule off the Health Score rises, because fewer rows are rejected. The data are worse."; `unvalued_rows` (only if `rows_unvalued` > 0) "Rows that would count but have no usable amount in {currency}: {n}. They are not in the amount, so the upper bound does not cover them."; `no_impact_block`.
- On the synthetic data the planted rows of R02 and R04-R07 are cancelled bookings (A-009), so those rules show rows and `carried` but a phantom of 0. The page must explain that, not hide it.

## F2: safe operating zone
```python
class SurfaceAxisIn(BaseModel):  # api/routes/surface.py
    """The lever value that an axis varies; `key` is a dimension value or "*"."""

    lever: str
    key: str


class SurfaceRequest(SimulateRequest):
    """A scenario and two axes. An axis overrides the same (lever, key) in `levers`."""

    x: SurfaceAxisIn
    y: SurfaceAxisIn
    size: int = Field(default=15, ge=5, le=21)  # validator: odd


class SurfaceAxisOut(BaseModel):
    """Values of one axis, ascending, 0 included."""

    lever: str
    lever_label: str
    kind: Literal["price", "capacity", "demand", "cost"]
    dimension: str | None
    key: str
    values: list[Num]


Reliability = Literal[
    "unidentified_elasticity", "extrapolated", "reaction_ignored", "in_observed_range"
]


class SurfaceCellOut(BaseModel):
    """Change against the baseline at `(x.values[ix], y.values[iy])`, point estimate."""

    ix: int
    iy: int
    revenue: Num
    profit: Num | None
    reliability: Reliability
    borders: bool
    safe: bool


class SurfaceLineOut(BaseModel):
    """A piece of the break-even line in lever units."""

    x0: Num
    y0: Num
    x1: Num
    y1: Num


class SurfaceContourOut(BaseModel):
    """Break-even line of one output; empty when the sign does not change on the grid."""

    output: Literal["revenue", "profit"]
    lines: list[SurfaceLineOut]


class SurfaceResponse(BaseModel):
    """Grid of point estimates over two levers."""

    profile: str
    data_version: str
    output: Literal[
        "revenue", "profit"
    ]  # profit if the profile has costs; `safe` and `borders` refer to it
    use_elasticity: bool
    baseline_months: list[str]
    x: SurfaceAxisOut
    y: SurfaceAxisOut
    cells: list[SurfaceCellOut]  # rows of y, then x
    contours: list[SurfaceContourOut]
    unidentified_groups: list[str]
    notices: list[NoticeOut]


def post_surface(ctx: CtxDep, body: SurfaceRequest) -> SurfaceResponse: ...
```
- **Axis values** (`metrics/surface.py`): `linspace(min, max, size)`, each `min + k·step` with `k` rounded to the nearest integer and at most `floor((max - min) / step + 1e-9)`, rounded to 9 decimals (`3 x 0.1` must not exceed `max`); the value nearest to 0 (the lower one on a tie) becomes 0; then distinct, ascending. A lever with few steps gives fewer points; fewer than two is a `RequestError`.
- **Evaluation.** Call `prepare_scenario` once with both axis values at 0: it validates and returns the masks per `(lever, key)`. Values of a lever's keys have disjoint masks, so for a cell `1 + a_kind = Π_levers (1 + Σ_keys v_key · mask_key)`, built with NumPy for all cells. An explicit key wins over `"*"` on the axes too.
```python
@dataclass(frozen=True)
class LeverGrid:  # engine/whatif.py; every array has shape (cells, segments), checked like Levers
    price: Array
    capacity: Array
    demand: Array
    cost: Array


def surface_deltas(
    base: Baseline, grid: LeverGrid, model: Model, *, use_elasticity: bool = True
) -> tuple[Array, Array | None]: ...  # change of revenue and profit, shape (cells,)


def zero_contour(
    x: Array, y: Array, z: Array
) -> tuple[tuple[float, float, float, float], ...]: ...  # z: (y, x)
```
- `_evaluate` is generalised to lever arrays of shape `(1 or cells, segments)` and shared, so the formula exists once. `simulate` must stay byte-identical (determinism hash of `experiments/whatif_check.py`).
- **Sign.** For signs only, `|z| <= 1e-12 · (Σ revenue + Σ costs of the baseline)` counts as 0: a month above `u_cap` gives a rounding error of either sign. The returned value is not changed.
- **Break-even line.** A grid point is *in* when `z >= 0`. On each square, an edge between an in point `a >= 0` and an out point `b < 0` is crossed at `t = a / (a - b)` from the in point. Saddle (in points on one diagonal): if the mean of the four values is `>= 0` the in points are connected and the lines cut off the two out corners, otherwise the two in corners. Lines of zero length are dropped. The delta is piecewise smooth (elasticity, cap), so the line is interpolated and not exact.
- `borders`: a horizontal or vertical neighbour is on the other side.
- **Reliability** per cell, first match wins, with the combined price change `p_s` of every segment:
  1. `unidentified_elasticity`: elasticity on, and a group with rented days and `p_s != 0` has `estimate ± Z95·se` containing 0 (the test of `verdict_of`);
  2. `extrapolated`: `p_s != 0` and `ln(1 + p_s)` outside `[log_price_low, log_price_high]` of its group; also with elasticity off;
  3. `reaction_ignored`: elasticity off and any `p_s != 0`. Without it a price rise assumed to cost no demand would look safe;
  4. `in_observed_range`.
- **`safe`** = output `>= 0` (after the sign rule) and `in_observed_range`. Zero is included: "safe" means "does not lose", the same side as the line, and the baseline itself is safe. `unidentified_groups` lists every group that meets test 1 in at least one cell.
- **Errors:** `x == y` 422 `same_axis`; even or out-of-range `size` 422 `validation_error`; unknown lever or key `invalid_request`; too many lever values `request_too_large`.
- **Keys.** `q` = `encode_json(request_json(req))` after removing the overridden pairs and empty levers, limit `MAX_REQUEST_JSON`; `x`, `y` = `<lever>@<quote_value(key)>`; `s` = size. Build the maker after the service has validated the levers. Nodes `x.<ix>`, `y.<iy>`, `cell.<iy>.<ix>.{revenue,profit}`, `line.<output>.<j>.{x0,y0,x1,y1}`. Units: `cell` `money`, all others `share`.
- **Formulas:** cells `whatif_formula` without its sentence on draws, plus "change = scenario - baseline at the point estimate, no noise"; lines "z = 0 between neighbouring grid points: t = a / (a - b)".
- **Notices:** `point_estimate` "Every cell is a point estimate, not a probability. Open a cell in the simulator to run the Monte Carlo."; `interpolated_line` "The break-even line is interpolated between grid points."; `no_observed_range` (a demand, capacity or cost lever is an axis or in force) "Demand, capacity and cost levers have no observed range: nothing checks how far they can go."; `unidentified_elasticity` (groups in the context) "The data do not show how demand of these groups reacts to price; cells that change their price are not marked safe."; `elasticity_off`; `lever_outside_filter`; those of `prepare_scenario`.
- **Wording.** `safe` refers to `output`, whichever outcome the page draws, so the page names it. "Safe" checks price changes only: `no_observed_range` stands next to the count of safe cells.
- Clicking a cell writes both axis values to the levers in the link; `/whatif/simulate` then returns the same `point`. The words "optimal", "best" and "recommended" are not used.

## F3: concentration of a change
```python
class ConcentrationNodeOut(BaseModel):  # api/routes/concentration.py
    """A node of the hierarchy. `base` and `comparison` are those of the segments under it, so
    every factor repeats the totals; `effect` and `share` add up to the parent's."""

    id: str
    parent: str | None
    level: Literal["total", "factor", "entry_exit", "dimension"]
    factor: str | None
    dimension: str | None
    label: str
    path: dict[str, str]  # dimension id -> value, for the page's filters
    base: Num
    comparison: Num
    effect: Num
    share: Num | None  # of the gross movement; None when nothing moved
    size: Num


class ConcentratedSegmentOut(BaseModel):
    """One of the K segments with the largest absolute effect."""

    key: dict[str, str]
    effect: Num
    share: Num
    size_share: Num


class ConcentrationScopeOut(BaseModel):
    """Concentration of the total change or of one factor over the segments."""

    id: str  # "total" or a factor id
    label: str
    verdict: Literal["localized", "systemic", "no_change", "too_few_segments"]
    effect: Num
    gross: Num
    hhi: Num | None
    hhi_floor: Num | None
    effective: Num | None
    top_count: Num
    top_share: Num | None
    top_size_share: Num | None
    excess: Num | None
    top: list[ConcentratedSegmentOut]


class ConcentrationResponse(BaseModel):
    """Where the change of a metric sits."""

    profile: str
    data_version: str
    metric_id: str
    metric_label: str
    unit: str
    zero_mode: str
    table: str
    base: PeriodOut
    comparison: PeriodOut
    dims: list[str]
    change: Num
    residual: Num
    segments: Num
    not_drawn: Num
    scopes: list[ConcentrationScopeOut]  # total first, then factors in metric order
    nodes: list[ConcentrationNodeOut]  # parents before children
    notices: list[NoticeOut]


def get_concentration(  # as get_decomposition, plus dims
    ctx: CtxDep,
    metric_id: str | None = None,
    base_from: date | None = None,
    base_to: date | None = None,
    period_from: date | None = None,
    period_to: date | None = None,
    filters: FiltersParam = None,
    zero_mode: ZeroModeParam = "entry_exit",
    dims: Annotated[list[str] | None, Query()] = None,
) -> ConcentrationResponse: ...
```
- **`dims`** must be a permutation of `segment_by` (default: `segment_by`); otherwise 422 `invalid_dims`. A leaf is always one segment, so the tree and the concentration describe the same cells.
- **Hierarchy.** Leaves: `E[i, k]` for factor `k` and `entry_exit[i]` of the finished `decompose()`. The entry/exit branch exists only when some `entry_exit[i] != 0`. `share = Σ_leaves |E| / G` with `G = Σ_i Σ_k |E[i, k]| + Σ_i |entry_exit[i]|`, so shares add up to 1.
- **Size** of a leaf is `Σ_c |V0_c,i|` over the components `c` of the metric; a parent is the sum of its children. For a product metric this is `|base|`. For profit it is revenue plus costs: a segment near break-even is not small, and `|base|` would hide it. Segments with size 0 (entrants) have no area in the chart; they stay in `nodes`, in the table and in every sum, so the total node equals `change`, and are counted in `not_drawn`.
- **Concentration** over the `n` segments of the selection, `E_i` = segment change for the total, factor effect otherwise; `|E_i| <= tolerance` counts as 0:
```python
TOP_PART, TOP_SHARE_MIN, EXCESS_MIN, MIN_SEGMENTS = 5, 0.50, 0.10, 3  # engine/concentration.py


@dataclass(frozen=True)
class Concentration:
    verdict: Verdict
    gross: float  # Σ|E_i|
    hhi: float | None  # Σ s_i², s_i = |E_i| / gross
    hhi_floor: float | None  # 1/n
    effective: float | None  # 1/hhi
    top: tuple[int, ...]  # K = min(ceil(n / TOP_PART), moved) by |E_i|, then by larger w_i
    top_share: float | None
    top_size_share: float | None  # share of the same K segments in Σ w_i


def concentration(effects: Array, weight: Array, tolerance: float) -> Concentration: ...
```
- `w_i = Σ_c (|V0_c,i| + |V1_c,i|)`; `tolerance = ROUNDING_RTOL · result.scale` with `ROUNDING_RTOL = 1e-7`, passed in because `engine` cannot import `metrics`. Stored money is rounded to 0.01, so a factor that never moves still gets an effect of a few cents; with the float tolerance `NOISE_RTOL` it was called localized. Measured over windows of 1, 3 and 12 months on tiers S and T: the largest rounding effect is 1.3e-8 of the scale, the smallest real one 8.0e-6. The hierarchy keeps `NOISE_RTOL` and stays exact.
- Only segments that moved can be in the top K, and of equal effects the larger weight comes first: otherwise segments that stood still could fill the top and the verdict would depend on their order.
- **Verdict,** first match wins: `too_few_segments` for `n < 3` (with two segments the top one always has half); `no_change` when `gross <= tolerance` (ratios `None`, `top` empty); `localized` when `top_share >= 0.50` and `excess = top_share - top_size_share >= 0.10`; else `systemic`. The second condition keeps a proportional change in a business with one dominant segment systemic. Entry/exit has no scope of its own: it is concentrated by definition.
- **Keys:** `decomposition_maker("conc", ...)` parameters plus `d` = dims joined by `,` (always present). Node ids: `total`, `fx.<factor>`, `fx.entry_exit`, then `.<j>` per level, `j` = position of the value among the sorted values of that dimension in the selection. Explain nodes: `change`, `residual`, `segments`, `not_drawn`, `node.<id>.{base,comparison,effect,share,size}`, `scope.<id>.<field>`, `scope.<id>.top.<j>.{effect,share,size_share}`. Units: `segments`, `not_drawn`, `top_count` `count`; `*share` `share`; `excess` `points`; `hhi`, `hhi_floor`, `effective` `None`; the rest the metric's unit.
- **Labels:** factor label of the registry, "Entry/Exit", `value_labels.get(value, value)`.
- **Notices:** `accounting_split` "An accounting split of the change, not evidence of a cause."; `conventions` "Localized means: the top fifth of the segments carries at least half of the movement and at least 10 points more than its size. The limits are conventions, not a test."; `segments_not_drawn` when `not_drawn` > 0; those of `decompose`.

## F4: scenario backtest
**Question.** Had we known the prices and the capacity of a past period, would the model have predicted its result? This is not E4: E4 (Phase 8) compares two models per class. On synthetic data it tests the method, not a market.
- **Horizon.** `N` complete months. Default `H = min(12, N // 3)`, the last `H` months: 36 months give training on 24 and a test on 12, as in KB §4.4; 6 months give 4 and 2. Base = the same months 12 earlier if the data reach back that far, else the `H` months right before (`season_matched = false`). Training = every month before the horizon, at least 3.
- **`insufficient_history`** (HTTP 200, `result = None`, `message` set): fewer than 4 months, too little training, no base, or `EngineError` from either fit (elasticities not identified).
- **Errors:** one end of the horizon only 422 `invalid_period`; not whole months, or more than 12 (the base would overlap the horizon) 422 `invalid_horizon`; outside the data, bad filter or no rows for the filters `invalid_request`.
- **No leakage.** Forecast elasticity: `fit_model(until=horizon.start)`. Hindsight: `fit_model(until=horizon.end)`, used only to explain the error. Both ignore the filters, like the simulator. The horizon enters the forecast only through the replayed levers.
- **Arrays.** `read_baseline` for base and horizon, both with the groups of the forecast fit, aligned on the union of segments with zeros; column `t` pairs base month and horizon month.
- **Replayed levers,** one value per key for the whole horizon, as a slider would hold it, from the first lever of kind `price` and of kind `capacity` in the profile (`"*"` without `by`):
  - `p_k = Σ P1·R0 / Σ P0·R0 - 1` over the cells of `k` with rented days in both periods;
  - `f_k = Σ A1 / Σ A0 - 1`, at least `-1 + 1e-9` because `Levers` needs values above -1.
  - No cells or a zero denominator: `value = None`, lever 0. Values are not clipped; `outside_slider` compares with `min`/`max`, `extrapolated` with the price range of the forecast fit. Demand and cost levers are 0.
- **Forecast** per segment-month, the formula of the simulator without noise; costs at the base rates `c0, m0, r0, o0`:
```
R^ = min(R0 (1 + p)^eps^, cap A0 (1 + f)),  P^ = P0 (1 + p),  A^ = A0 (1 + f)
Revenue^ = R^ P^;  Profit^ = R^ P^ - c0 R^ - m0 R^ P^ - o0 - r0 A^
```
**Attribution of Actual - Forecast.** With `X^ = (1 + p)^eps^`, `X = (P1 / P0)^eps_h` (`eps_h` = hindsight), `D^ = R^ / X^`, `D = R1 / X`, each term is a product and is split by `engine.lmdi.decompose` (rows = segment-months, forecast = base period, `entry_exit` mode):

| Term | Sign | Factors |
|---|---|---|
| revenue | +1 | `demand` D, `reaction` X, `price` P |
| cost per rented day | -1 | `unit_cost` c, `demand`, `reaction` |
| cost as a share of revenue | -1 | `revenue_share` m, `demand`, `reaction`, `price` |
| cost per available day | -1 | `fixed_rate` r, `capacity` A |
| other cost | -1 | `other_cost` o |

- `composite.combine` adds the terms with their signs. Components: `volume` = demand + capacity; `price` = reaction + price; `cost_drift` = the four rates; `entry_exit` = cells LMDI cannot split (a zero or a change of sign), listed only when a cell is non-zero. A revenue-only profile has the first term only and `profit = None`.
- `X` uses the cell's own price ratio, not `p`: with `p`, the reaction to a price that differs from the single lever value would be booked as volume. `X = 1` where the ratio is undefined; such a cell goes to `entry_exit`.
- Where the cap binds, `D^` is below `R0`, so the cut counts as volume. The sum is exact whatever `eps_h` is: a wrong hindsight elasticity moves money between `volume` and `price`, not the total.
- **Interval:** `simulate(base, levers, model)` with the forecast fit and `n_draws` of the profile; per month P5 and P95 of `scenario`. Seed: `scenario_seed` with the salt `profile|seed_salt|backtest|horizon|segments`.
- **Errors of the forecast.** `wape = Σ_t |Actual_t - Forecast_t| / Σ_t |Actual_t|` over monthly totals; `wape_cells` the same over segment-months, where errors cannot offset each other; `bias = (Σ Forecast - Σ Actual) / |Σ Actual|`, positive = forecast too high. `None` for a zero denominator. No target or grade is shown.
```python
class BacktestTermOut(BaseModel):  # api/routes/backtest.py
    """A component of actual minus forecast."""

    id: Literal["volume", "price", "cost_drift", "entry_exit"]
    label: str
    value: Num


class BacktestMonthOut(BaseModel):
    """One month of the horizon."""

    month: date
    base_month: date
    predicted: Num
    actual: Num
    low: Num
    high: Num
    inside: bool


class BacktestOutcomeOut(BaseModel):
    """Forecast against actual for one output; predicted + terms = actual."""

    output: Literal["revenue", "profit"]
    base: Num
    predicted: Num
    actual: Num
    error: Num  # actual - predicted
    terms: list[BacktestTermOut]
    residual: Num
    wape: Num | None
    wape_cells: Num | None
    bias: Num | None
    months_inside: Num
    months: list[BacktestMonthOut]


class BacktestLeverOut(BaseModel):
    """A realised change replayed as a lever."""

    lever: str
    lever_label: str
    kind: Literal["price", "capacity"]
    key: str
    value: Num | None
    outside_slider: bool
    extrapolated: bool | None  # None for capacity


class BacktestElasticityOut(BaseModel):
    """Elasticity known before the horizon, and in hindsight, with 95 % intervals."""

    group: str
    estimate: Num
    ci95_low: Num
    ci95_high: Num
    hindsight: Num
    hindsight_low: Num
    hindsight_high: Num
    unmeasured: bool  # one of the intervals contains 0


class BacktestGroupOut(BaseModel):
    """Revenue of one elasticity group over the horizon."""

    group: str
    predicted: Num
    actual: Num
    wape: Num | None


class BacktestOut(BaseModel):
    """The replay."""

    base: PeriodOut
    training: PeriodOut
    season_matched: bool
    revenue: BacktestOutcomeOut
    profit: BacktestOutcomeOut | None
    levers: list[BacktestLeverOut]
    elasticity: list[BacktestElasticityOut]  # groups of the selection
    unmeasured: list[str]
    groups: list[BacktestGroupOut]


class BacktestResponse(BaseModel):
    """Would the model have predicted a period we already know?"""

    profile: str
    data_version: str
    status: Literal["ok", "insufficient_history"]
    message: str | None  # set unless ok
    horizon: PeriodOut | None
    result: BacktestOut | None  # set only when ok
    notices: list[NoticeOut]


def get_backtest(
    ctx: CtxDep,
    horizon_from: date | None = None,
    horizon_to: date | None = None,
    filters: FiltersParam = None,
) -> BacktestResponse: ...
```
- `engine/backtest.py` (pure): `predict(base, levers, model) -> Prediction` (arrays per segment-month) and `attribute(base, actual, levers, model, hindsight) -> tuple[CompositeDecomposition, CompositeDecomposition | None]` (revenue, profit).
- **Keys.** `h` = `period_text` of the resolved horizon, also when it was the default. Nodes with `<o>` = `revenue | profit`: `<o>.{base,predicted,actual,error,residual,wape,wape_cells,bias,months_inside}`, `<o>.fx.<term>`, `<o>.month.<YYYY-MM>.{predicted,actual,low,high}`, `lever.<j>.value`, `elasticity.<j>.<field>`, `group.<j>.{predicted,actual,wape}`. Units: `wape*`, `bias`, `lever` `share`; `elasticity` `elasticity`; `months_inside` `count`; the rest `money`.
- **Labels** (set in `metrics/backtest.py`): "Volume and capacity", "Price and reaction to price", "Cost rates", "Entry and exit".
- **Notices:** `known_decisions` "Prices and capacity of the horizon are taken as known. The average price also reflects discounts and mix, not only decisions."; `no_trend` "The model has no trend: growth, inflation and events shared by all segments appear as volume."; `hindsight_estimate` "The split between volume and price uses an elasticity estimated with the horizon included. It is an estimate too."; `unmeasured_groups` (groups in the context) "For these groups an interval contains 0, so their split between volume and price is not reliable."; `interval_scope` "The 90 % interval covers the elasticity and monthly noise, not a change of the market."; `season_not_matched` "The base is the months right before the horizon, so the season is part of volume."; `levers_not_replayed`; `extrapolated_prices`; those of `read_baseline`.

## File ownership
| Who | Files (with their tests) |
|---|---|
| BE-1 | `metrics/blast.py`, `metrics/queries/blast.sql`, `api/routes/blast.py` |
| BE-2 | `engine/whatif.py`, `metrics/surface.py`, `api/routes/surface.py` |
| BE-3 | `engine/concentration.py`, `metrics/concentration.py`, `api/routes/concentration.py` |
| BE-4 | `engine/backtest.py`, `metrics/backtest.py`, `api/routes/backtest.py` |
| FE-1 / FE-2 / FE-3 / FE-4 | `web/src/features/lineage` / `features/whatif` / `features/decomposition` / `features/backtest` (new page `/backtest`, capability `whatif`) |
| Lead | `metrics/{models,whatif}.py`, `profiles/*.yaml`, `api/app.py`, `api/routes/lineage.py` (`HANDLERS`), `api/routes/whatif.py` (`whatif_formula` split from its sentence on draws), `docs/openapi.json`, `web/src/{api,test,shell,state}/**`, `routes.tsx`, `tests/api/test_api_{openapi,explain_units,data_access}.py`, `docs/PROGRESS.md`, `docs/assumptions.md` |

New backend tests: `tests/{engine,metrics}/test_<module>.py` and `tests/api/test_api_<module>.py` of the owner. BE-4 reads `engine/whatif.py` but does not change it. A change to a frozen model goes through the lead.

## Test obligations
- **F1:** counts against a hand-made quarantine (counted, not counted, foreign, no amount, malformed payload, spaces around the flag); `carried` equals `materiality`; `fixed_costs` unaffected and profit partial with sign +1; profile without `impact` and without `quality`; empty, repeated, unknown and warning-rule selections; nodes and edges equal `GET /lineage`; invalid blocks rejected at load.
- **F2:** every cell equals `point_delta` of the same levers (relative 1e-12 of the scale; hypothesis over levers, `"*"` with an explicit key, two levers of one kind) and `simulate.point` through the API; axis values are valid lever values with 0, also for few steps and an asymmetric range; contour of a plane is exact, both saddle cases, zero plateau, no sign change; reliability precedence and each class; elasticity off is never safe with a price change; revenue-only profile; `simulate` bytes unchanged.
- **F3:** children add up to the parent (effect, share, size; relative residual < 1e-12) for 1, 2 and 3 dimensions, both zero modes, sum and product metrics; the order of `dims` changes no scope; a proportional change with a dominant segment is systemic; one moved segment is localized; n = 0, 1, 2; no change; entrants counted in `not_drawn`; both profiles.
- **F4:** changing values inside the horizon does not change the forecast elasticity; zero levers reproduce the base; the forecast total equals base + `point_delta`; terms add up to the error (relative residual < 1e-12, hypothesis with zeros, cap, negative `c`, any hindsight value); a planted demand, price or rate change lands in its component; closed and new keys; default horizon for 36, 24, 6 and 3 months; every error code; revenue-only profile; same request, same bytes.
- **All:** each key explains to its own value and unit; `test_api_openapi` (20 operations); both profiles or the capability error; Vitest, axe, no domain strings. Tests on tier T accept `insufficient_history` and unidentified groups. Latency is measured against 300 ms (F2) and 500 ms (the others) before any cache is added.

## Consequences
- Positive: four questions answered from served data; the LMDI, What-If and lineage code is reused, no second formula for the scenario.
- Negative: the zone can be almost empty when an axis changes the price of an unidentified group (SUV on `S-42`), which is the honest answer. A surface carries up to 882 cell numbers with long keys. The backtest fits two models per request. Blast radius depends on a hand-written `impact` block.

## Rejected alternatives
- Re-running the gate without a rule: needs bronze and an ETL run; the served file has the quarantine only.
- Probability of a gain per cell: a Monte Carlo run per cell, and an unmeasured elasticity would still make it look certain.
- Marking the best cell: an optimiser over biased elasticities (ADR-0020).
- HHI alone as the verdict: a business with one dominant segment would always be "localized".
- Attribution with the elasticity planted by the generator: ground truth the system must not use.
- Replaying monthly prices per segment: a finer forecast than any scenario the simulator can express, so it would test another model.

## Amendment (2026-12-24): what the views may claim
The audit `docs/audits/full_system_audit_post_expansion.md` found correct numbers under words that promised more. No formula changes; where this section and the text above differ, this section holds.

- **F3, shared factors (H-1, A-053).** New verdict `shared_factor`, tested after `no_change` and before `too_few_segments`: a factor whose terms are all totals of the selection has no indices, no `top` and no children in the tree, unless the selection is a single segment. Notice `shared_factors` names them. `drivers` of `/decomposition` carries `shared` and no groups for them.
- **F3, K (H-2).** `K = min(ceil(n / 5), moved)` stands as written. The property test expected `ceil(n / 5)` and failed at random; the engine was right.
- **F2, wording (A1-04, A4-02).** No cell is called "safe" any more; only the panel keeps the name of the feature. A cell shows "no loss at the point estimate", and the page says that this is not a probability; hatched cells are "not counted". The field `safe` of the API keeps its name and meaning. The page also says that the cards show the median of the simulation and may differ a little from the cell.
- **What-If and F2, levers without a range (A1-03).** `/whatif/simulate` returns `no_observed_range` too, and both return `capacity_keeps_demand` when a capacity lever is in force: below the cap no demand is lost, so the saving of a smaller capacity is an upper limit. The hard cap of ADR-0016 stays.
- **F4, coverage and cost rates (A1-05, A5-11).** `months_expected` = 0.9 · months stands next to `months_inside`. Notice `frozen_cost_rates` is shown next to the profit figures with the size of the cost-rate term. The interval of What-If links to this page.

## Amendment (2026-12-26): what changed behind a shared factor
Requested by the human. F3 still gives a shared factor no place, no indices and no tiles. `/decomposition/concentration` now also returns `shared_factor_breakdown`: for each measure such a factor is made of, the value in P0 and P1 and the change per value of one dimension: the first of `segment_by` with `kind: organizational` in the profile, else the first of `segment_by` (A-053). These are changes of a measure. They add up to the total of that measure, not to the effect of the factor, and the page says so. A notice tells when the periods differ in length. The API has 23 operations since that day (ADR-0024, A-030).
