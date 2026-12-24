# ADR-0021: Data trust in money, executive report, release diff, unmeasured price reactions

- Status: accepted
- Date: 2026-12-24
- Amends: ADR-0020 (timing of F5 and F6; adds Release Diff). Relates to: ADR-0008, ADR-0014, ADR-0017, A-030

## Context
ADR-0020 put F5 (report) and F6 (data trust) after Phase 8. Release Diff (`POST_SPRINT_SENIOR_IDEAS.md` 2.2) had no decision. `publish()` replaces the live file, so the previous release is lost. The human approved all of this before Phase 8 on 2026-12-24 (relayed by the sprint lead).
Invariants: `analytic.duckdb` stays read-only for the API; its `content_hash` and the SHA-256 of `S-42` do not change; no domain strings in `web/src` or `engine/`; every number is a `Num` whose key recomputes it; no request value in SQL text or in a path.

## Decision A: value carried by rejected rows
```yaml
quality: {amount_field: price_total, currency_field: currency}                                  # car_rental
quality: {amount_field: adr, quantity_fields: [stays_in_weekend_nights, stays_in_week_nights]}  # hotel_bookings
```
```python
class QualityDef(_Strict):  # metrics/models.py; Profile.quality: QualityDef | None = None
    amount_field: Identifier
    currency_field: Identifier | None = None
    quantity_fields: list[Identifier] = []


class MaterialityCounts(BaseModel):  # api/routes/quality.py
    """Rejected rows by whether they can be valued; the three counts add up to the rejected rows."""

    value: Num | None  # None when rows_valued is 0
    rows_valued: Num
    rows_other_currency: Num
    rows_no_amount: Num


class MaterialityRuleOut(MaterialityCounts):
    """One error rule with rejected rows."""

    rule_code: str


class MaterialityOut(BaseModel):
    """Value carried by rejected rows; not lost revenue."""

    note: str
    total: MaterialityCounts
    rules: list[MaterialityRuleOut]  # catalog order, only rules with rejected rows


# QualitySummaryResponse gains: materiality: MaterialityOut | None   (None: no `quality` block)
```
- **Validation at load:** the fields must be distinct and exist in the payload: `ingest.source_columns`, or `contracts.schemas.BOOKINGS` without `ingest`. Otherwise a typo would show as "no usable amount". They are JSON keys, not SQL identifiers, and stay out of `Catalog.allow_list`.
- **Buckets, first match wins:** other currency (field given; value differs from `currency.code` or is missing), valued, no usable amount (amount or summed quantity missing, unreadable or negative). Zero is valued. No rule code is special.
```sql
-- name: quarantine_value      ({quantity}: `1`, or one term per field joined by ` + `, see below)
WITH rejected AS (
  SELECT rule_code, CASE WHEN json_valid(raw_payload) THEN raw_payload END AS payload
  FROM quarantine_records WHERE CAST($batch_id AS VARCHAR) IS NULL OR batch_id = $batch_id
), typed AS (
  SELECT rule_code, {quantity} AS quantity,
         TRY_CAST(json_extract_string(payload, CAST($amount_path AS VARCHAR)) AS DECIMAL(18, 2)) AS amount,
         CAST($currency_path AS VARCHAR) IS NULL OR coalesce(
           json_extract_string(payload, CAST($currency_path AS VARCHAR)) = $currency, FALSE) AS same_currency
  FROM rejected
), bucketed AS (
  SELECT *, CASE WHEN NOT same_currency THEN 'other_currency'
                 WHEN amount >= 0 AND quantity >= 0 THEN 'valued' ELSE 'no_amount' END AS bucket FROM typed)
SELECT rule_code, sum(amount * quantity) FILTER (WHERE bucket = 'valued') AS value,
       count(*) FILTER (WHERE bucket = 'valued') AS rows_valued,
       count(*) FILTER (WHERE bucket = 'other_currency') AS rows_other_currency,
       count(*) FILTER (WHERE bucket = 'no_amount') AS rows_no_amount
FROM bucketed GROUP BY rule_code ORDER BY rule_code
-- quantity term i: CAST(TRY_CAST(json_extract_string(payload, CAST($quantity_path_i AS VARCHAR)) AS INTEGER) AS BIGINT)
```
- Paths are bound as `"$." + field`. Totals are summed as `Decimal` in Python. Key kind stays `dq`; nodes `mat.total.<f>` and `mat.<rule>.<f>`, `<f>` = `value | valued | other_currency | no_amount`. Unit: `money` for `value`, else `count`; `explain_quality` answers `count` for everything today and needs the branch, a formula naming the fields, and this query.
- `note`: "Value carried by rejected rows, as the source wrote it. It is not lost revenue: a duplicate loses nothing, a cancelled record earns nothing, an implausible amount is counted as written, and the value of a record is not revenue spread by day."

## Decision B: report and re-run (frontend only)
- The report asks for its answers when the button is pressed and compares their `data_version`. If they differ it builds nothing and says so. `ScenarioList` has no version: a scenario enters with figures only if it is not `stale` and its `data_version` equals the report's; the others are listed by name as saved on older data.
- The summary sheet carries periods, filters, data label, run, data version and the omitted sheets. `downloadReport(report)` keeps its signature for the existing exports.
- "Run again" posts the stored `levers`, `filters` and `use_elasticity` to `POST /whatif/scenarios` with the name plus ` (run N)`. The base is cut so that the name fits 80 characters; a 409 tries the next N, at most 20 times. The old scenario stays (A-030).

## Decision C: release archive and release diff
**Archive.** `archive_outgoing(live_db, new_hash, *, monthly_table, settings) -> Path | None` in `etl/publish.py`, called by `pipeline.py` and `flat.py` after `validate()` and before `publish()`; `publish()` itself does not change.
- Reads `monthly_table` and `etl_meta` of the live file, writes them under the same names plus `release_meta(key, value)` with `published_at` (mtime of the live file, ISO, UTC). Rows travel as Arrow, so no path enters SQL. **Its connection to the live file must be closed before `publish()`, or `os.replace` fails on Windows.**
- Temp file `<version>.next.duckdb`, mtime set to `published_at`, then `os.replace` (an older archive of the same version is overwritten). After a successful `publish()`, `prune_releases(live_db)` deletes all but the 12 newest by mtime, so a failed publication costs no history. Returns `None` without a live file, without a hash, or when the hash is equal. Any exception is logged as a warning and publishing goes on.
```python
# common/releases.py; api/context.py imports VERSION_LENGTH from here instead of defining it
VERSION_LENGTH = 16
KEEP_RELEASES = 12


def version_of(content_hash: str | None) -> str | None: ...  # None unless lower-case hex
def releases_dir(live_db: Path) -> Path: ...  # <dir>/releases/<live_db.stem>
def release_path(live_db: Path, version: str) -> Path: ...  # ValueError unless ^[0-9a-f]{16}$
def archived_versions(live_db: Path) -> dict[str, Path]: ...  # directory listing, strict pattern
```
**Endpoint.** `GET /audit/release-diff`, `operation_id="release_diff"`, tag `audit`; `profile`, `metric_id`, `base_version`, `month` (YYYY-MM-01), `filters`. No capability gate. Listed: archives whose version is not the live one, plus the live one. An archive that cannot be opened, or whose `etl_meta` hash does not start with its file name, is left out with a notice. `base_version` is looked up in that list: 422 `unknown_release` if absent or live. Default: the newest `published_at`.
```python
class ReleaseOut(BaseModel):
    """A published version of the data."""

    version: str
    run_id: str | None
    as_of: date | None
    published_at: datetime | None
    live: bool


class ReleaseMetricOut(BaseModel):
    """One metric over all shared months (independent of `month`)."""

    id: str
    label: str
    unit: str
    revised_months: Num
    change: Num


class ReleaseMonthOut(BaseModel):
    """One shared month of the requested metric."""

    month: date
    base: Num
    comparison: Num
    change: Num
    revised: bool


class ReleaseEffectOut(BaseModel):
    """Effect of a factor (or entry/exit) on the revision."""

    id: str
    label: str
    kind: Literal["factor", "entry_exit"]
    value: Num


class ReleaseValueOut(BaseModel):
    """One value of a dimension."""

    value: str
    base: Num
    comparison: Num
    change: Num


class ReleaseBreakdownOut(BaseModel):
    """The revision by one dimension."""

    dimension: str
    label: str
    rows: list[ReleaseValueOut]


class ReleaseSegmentOut(BaseModel):
    """A revised (month, segment) cell."""

    month: date
    key: dict[str, str]
    base: Num
    comparison: Num
    change: Num


class ReleaseDiffOut(BaseModel):
    """`months` and `metrics` cover every shared month; the rest covers `month`, or all when it is null."""

    shared_months: Num
    revised_months: Num
    new_months: list[date]
    dropped_months: list[date]
    metrics: list[ReleaseMetricOut]
    months: list[ReleaseMonthOut]
    base_value: Num
    comparison_value: Num
    change: Num
    residual: Num
    effects: list[ReleaseEffectOut]
    by_dimension: list[ReleaseBreakdownOut]
    segments: list[ReleaseSegmentOut]  # 10 largest by |change|, zero changes left out


class ReleaseDiffResponse(BaseModel):
    """The live release against an older one."""

    profile: str
    data_version: str  # data_version = the live release
    status: Literal["single_release", "incompatible", "compared"]
    message: str | None
    releases: list[ReleaseOut]  # newest first
    base_version: str | None
    metric_id: str
    metric_label: str
    unit: str
    month: date | None
    diff: ReleaseDiffOut | None  # set only when compared
    notices: list[NoticeOut]  # different_run, nothing_revised, no_shared_months, release_unreadable
```
- **Method.** One `segment_series_query` per release over its own coverage, for the measures of all profile metrics. A month is shared, new or dropped by coverage, never by filtered rows; an empty release has no months. A shared month without rows for the filter counts as zero (entry/exit), as in the bridge. Each revised month goes through `_align`, `decompose_product` and `combine` with P0 = old and P1 = new release (`entry_exit` mode); effects add up over months.
- **Revised** = in at least one segment, a measure the metric reads differs between the releases, compared as the exact `Decimal` of the query, without tolerance. So a month whose segments offset each other is revised with change 0.00. Unrevised months skip the engine. Values and changes come from the decimals; `residual` = change - effects - entry/exit.
- **Incompatible:** the archived table lacks a column the profile reads (checked in the catalog of the file, not by a failed query). `message` is set for every status except `compared`.
- **Counts are `Num`** (unit `count`), so there is no new exemption.
- **Explain.** Kind `release`; parameters `p`, `m`, `v` (the resolved base version, also when it was the default), `mo` (optional), `f`. Nodes: `shared_months`, `revised_months`, `metric.<id>.{revised_months,change}`, `month.<YYYY-MM>.{base,comparison,change}`, `total.{base,comparison,change,residual}`, `fx.<factor|entry_exit>`, `dim.<dim>.<j>.*`, `seg.<j>.*`. Queries are named `base_release_<version>` and `live_release_<version>`; inputs give version, run and as-of date of both. Lineage is that of the monthly table; a note says that the base side is read from its archived copy. A key whose base was pruned or went live answers 422 `unknown_release`.

## Decision D: unmeasured price reactions
```python
class UnmeasuredOut(BaseModel):
    """Groups with a changed price whose reaction to price the data do not show."""

    groups: list[str]
    leading: bool


# WhatIfResponse gains: unmeasured: UnmeasuredOut | None = None
```
- From the entries of `_robustness`: `groups` = verdict `unmeasured`; `leading` = Σ|effect| > 0 and Σ|effect| over `groups` is at least half of Σ|effect| over all entries. `effect` is profit, or revenue without costs, at the point estimate with the other levers in force. No amount is returned.
- **`leading` covers only the price part.** Demand, fleet and cost levers may move the result more. Its size rests on the same unmeasured estimates. Groups with mixed prices have no verdict and are not in the sum (notice `robustness_mixed_prices`). The page may say "at least half of the price effect", never "most of the forecast".
- **`None`** means no price lever, no unmeasured group, `use_elasticity=false` (no reaction is assumed for anyone; notice `elasticity_off`), or a result saved before this field. The page must not read it as "measured". TypeScript sees an optional field.

## File ownership
| Who | Files (with their tests) |
|---|---|
| BE-1 | `metrics/{quality,models}.py`, `queries/quality.sql`, `api/routes/quality.py`, `profiles/*.yaml` |
| BE-2 | `common/releases.py`, `etl/{publish,pipeline,flat}.py`, `metrics/releases.py`, `api/routes/{releases,lineage}.py`, `api/{app,context}.py` |
| BE-3 | `metrics/whatif.py`, `api/routes/whatif.py` |
| FE-1 / FE-2 | `features/quality` / `lib/excel*`, `features/{report,scenarios,overview}` |
| FE-3 | `features/{releases,whatif}`, `shell/pages.ts`, `routes.tsx`, `state/urlState.ts` |
| Lead | `docs/openapi.json`, `web/src/api/**`, `web/src/test/**`, `tests/api/test_api_{openapi,explain_units}.py`, `docs/PROGRESS.md`, `docs/assumptions.md` |

Order: response models first; the lead then regenerates the contract, types and fixtures once; frontend work builds on that.

## Test obligations
- **A:** the three counts equal the rule's rejected rows; foreign, missing, unreadable, negative and malformed payloads; a rule with only foreign rows has no value; empty quarantine; `batch_id`; profile without the block; hotel product by hand; unknown field rejected at load.
- **B:** workbook figures equal the API; mixed versions refuse; older scenarios listed without figures; omitted sheets for a profile without What-If; name cutting and 409.
- **C:** archive skipped, written, pruned and failing without blocking publish; content hash and served tables unchanged by it; same content twice gives one release; a corrected row through `run_flat` twice; residual within `RESIDUAL_RTOL` for sum and product metrics; offsetting segments; entry/exit; new and dropped months; path-like `base_version` gives 422; no handle left on live or archive files; both profiles.
- **D:** `leading` on both sides of one half; elasticity off; no price lever; a stored result without the field still parses.
- **All:** every key explains to its own value and unit; `test_api_openapi` (16 operations); Vitest, axe, no domain strings.

## Consequences
- Positive: rejected rows get a weight, a changed closed month gets a cause, the forecast says where it is blind. No published table changes.
- Negative: history starts with the first publication after this change, so `S-42` shows `single_release` until then. The release list opens up to 12 small files per request; measure it against the 500 ms target before adding any cache. Publishing another tier over the same file makes it a release of a different run (notice only). A schema change makes older archives incompatible.

## Rejected alternatives
- Impact classes per rule (exact, upper bound, none): needs rule codes or a judgement in YAML; the note carries the caveat.
- Whole-database copies, or Parquet plus a registry in SQLite: large, or two stores to keep in step; a small DuckDB file works with the existing SQL.
- A tolerance for "revised": hides cents, which is what a closed month is checked for.
