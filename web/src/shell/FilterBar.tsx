import { Check, Link2, Printer, RotateCcw } from "lucide-react";
import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useQualityQuery } from "@/api/queries";
import type { MetaSchema } from "@/api/types";
import { FilterPopover } from "@/components/Popover";
import { Select } from "@/components/Select";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/QueryState";
import { percent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useApp, valueId, valueLabel } from "@/state/appContext";
import { encodeFilters, type Filters } from "@/state/urlState";
import { PAGES, type PageDef } from "./pages";
import { AuditPeriodPicker } from "./AuditPeriodPicker";
import { PeriodPicker } from "./PeriodPicker";

function DimensionFilter({
  dimension,
  filters,
  onChange,
}: {
  dimension: MetaSchema["dimensions"][number];
  filters: Filters;
  onChange: (filters: Filters) => void;
}) {
  const { meta } = useApp();
  const selected = filters[dimension.id] ?? [];
  const summary =
    selected.length === 0
      ? "All"
      : selected.length <= 2
        ? selected.map((v) => valueLabel(meta, dimension.id, v)).join(", ")
        : `${selected.length} of ${dimension.values.length}`;
  const set = (values: string[]) => {
    onChange({ ...filters, [dimension.id]: values });
  };
  return (
    <FilterPopover label={dimension.label} value={summary} active={selected.length > 0}>
      <fieldset className="min-w-44 space-y-1">
        <legend className="sr-only">{dimension.label}</legend>
        {dimension.values.map((value) => (
          <label
            key={value}
            className="flex items-center gap-2 rounded px-1.5 py-1 hover:bg-accent-tint"
          >
            <input
              type="checkbox"
              className="size-4 accent-accent"
              checked={selected.includes(value)}
              onChange={(event) => {
                set(
                  event.target.checked ? [...selected, value] : selected.filter((v) => v !== value),
                );
              }}
            />
            {valueLabel(meta, dimension.id, value)}
            <span className="ml-auto pl-4 text-xs text-ink-muted">
              {valueId(meta, dimension.id, value)}
            </span>
          </label>
        ))}
        <Button
          variant="ghost"
          disabled={selected.length === 0}
          onClick={() => {
            set([]);
          }}
        >
          Show all
        </Button>
      </fieldset>
    </FilterPopover>
  );
}

function HealthBadge({ profile }: { profile: string | undefined }) {
  const quality = useQualityQuery(profile);
  const { search } = useLocation();
  if (quality.isError) {
    return (
      <Link
        to={{ pathname: PAGES.quality.path, search }}
        className="inline-flex h-8 items-center rounded border border-line-strong/60 px-2.5 text-sm text-ink-muted"
      >
        Data Health unknown
      </Link>
    );
  }
  if (!quality.data) return <Skeleton className="h-8 w-40" />;
  const { score, sla, meets_sla } = quality.data.health;
  if (!score) return null;
  return (
    <Link
      to={{ pathname: PAGES.quality.path, search }}
      className={cn(
        "inline-flex min-h-8 items-center gap-2 rounded border px-2.5 text-sm",
        meets_sla
          ? "border-positive/40 bg-positive-tint text-positive"
          : "border-warning/40 bg-warning-tint text-warning",
      )}
    >
      Data Health
      <span className="font-semibold">{percent(score.value, { digits: 2 })}</span>
      <span className="text-xs">
        {meets_sla ? "▲ meets" : "▼ below"} {percent(sla.value, { digits: 0 })} SLA
      </span>
    </Link>
  );
}

function CopyLink() {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const copy = () => {
    const done = (next: "copied" | "failed") => {
      setState(next);
      setTimeout(() => {
        setState("idle");
      }, 1800);
    };
    navigator.clipboard.writeText(window.location.href).then(
      () => {
        done("copied");
      },
      () => {
        done("failed");
      },
    );
  };
  const Icon = state === "copied" ? Check : Link2;
  return (
    <Button onClick={copy}>
      <Icon aria-hidden className="size-4" />
      <span aria-live="polite">
        {state === "copied" ? "Link copied" : state === "failed" ? "Copy failed" : "Copy Link"}
      </span>
    </Button>
  );
}

export function FilterBar({ page }: { page: PageDef }) {
  const { meta, url, metricId, periods } = useApp();
  const filters = url.filters ?? {};
  // The bridge has its own range of months; the pair would change nothing on screen.
  const bridge = page.path === PAGES.tree.path && url.overTime;
  const has = (kind: PageDef["filters"][number]) =>
    page.filters.includes(kind) && !(kind === "period" && bridge);
  const dirty = Boolean(
    url.metricId ??
    url.filtersText ??
    url.periods ??
    url.auditPeriod ??
    url.bridgeRange ??
    url.zeroMode ??
    url.get("segment"),
  );

  return (
    <section
      aria-label="Filters"
      data-print="hide"
      // On a narrow window the bar has many lines: sticking, it would cover the page.
      className="top-0 z-30 md:sticky flex flex-wrap items-center gap-2 border-b border-line bg-surface px-6 py-2.5"
    >
      {has("auditPeriod") && (
        <AuditPeriodPicker
          key={Object.values(url.auditPeriod ?? {}).join()}
          meta={meta}
          value={url.auditPeriod}
          onChange={(next) => {
            url.patch({ audit_from: next.period_from, audit_to: next.period_to });
          }}
        />
      )}
      {has("period") && (
        <PeriodPicker
          // A new pair resets the uncontrolled date inputs.
          key={Object.values(periods).join()}
          meta={meta}
          value={periods}
          explicit={url.periods !== null}
          onChange={(next) => {
            url.patch({ ...next });
          }}
        />
      )}
      {has("metric") && (
        <Select
          label="Metric"
          value={metricId}
          options={meta.metrics.map((m) => ({ value: m.id, label: m.label }))}
          onChange={(id) => {
            url.patch({ metric_id: id });
          }}
        />
      )}
      {has("dimensions") &&
        meta.dimensions.map((d) => (
          <DimensionFilter
            key={d.id}
            dimension={d}
            filters={filters}
            onChange={(next) => {
              url.patch({ filters: encodeFilters(next) });
            }}
          />
        ))}
      <div className="ml-auto flex flex-wrap items-center gap-2">
        <HealthBadge profile={url.profile} />
        <CopyLink />
        <Button
          disabled={!dirty}
          onClick={() => {
            url.patch({
              metric_id: undefined,
              filters: undefined,
              zero_mode: undefined,
              segment: undefined,
              base_from: undefined,
              base_to: undefined,
              period_from: undefined,
              period_to: undefined,
              audit_from: undefined,
              audit_to: undefined,
              bridge_from: undefined,
              bridge_to: undefined,
            });
          }}
        >
          <RotateCcw aria-hidden className="size-4" /> Reset Filters
        </Button>
        <Button
          size="icon"
          title="Print / PDF Report"
          aria-label="Print / PDF Report"
          onClick={() => {
            window.print();
          }}
        >
          <Printer aria-hidden className="size-4" />
        </Button>
      </div>
    </section>
  );
}
