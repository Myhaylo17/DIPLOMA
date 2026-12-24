import {
  FileDiff,
  FlaskConical,
  Gauge,
  GitCompareArrows,
  GitFork,
  History,
  LayoutDashboard,
  type LucideIcon,
  ShieldCheck,
  SlidersHorizontal,
  Workflow,
} from "lucide-react";
import type { MetaSchema } from "@/api/types";

/** Global filters a page reacts to; the others are hidden there but stay in the link. */
export type FilterKind = "period" | "auditPeriod" | "metric" | "dimensions";

export interface PageDef {
  path: string;
  label: string;
  /** One line under the title: what the screen proves (KB §6.5). */
  shows: string;
  zone: "business" | "audit";
  icon: LucideIcon;
  filters: FilterKind[];
  capability?: "whatif" | "scd2_audit";
}

export const PAGES = {
  overview: {
    path: "/",
    label: "Overview",
    shows: "What changed between two periods, and which segment to look at first.",
    zone: "business",
    icon: LayoutDashboard,
    filters: ["period", "metric", "dimensions"],
  },
  tree: {
    path: "/tree",
    label: "KPI Tree & Decomposition",
    shows: "Why the metric changed: every factor's share of the change, with nothing left over.",
    zone: "business",
    icon: GitFork,
    filters: ["period", "metric", "dimensions"],
  },
  whatif: {
    path: "/what-if",
    label: "What-If Simulator",
    shows: "What a decision is expected to bring over the next 12 months, and how sure that is.",
    zone: "business",
    icon: SlidersHorizontal,
    filters: ["dimensions"],
    capability: "whatif",
  },
  compare: {
    path: "/scenarios",
    label: "Scenario Comparison",
    shows: "Saved scenarios side by side: what each is expected to bring, and what it risks.",
    zone: "business",
    icon: GitCompareArrows,
    filters: [],
    capability: "whatif",
  },
  pit: {
    path: "/pit-audit",
    label: "SCD2 PIT Audit",
    shows: "How much history is distorted when today's values are applied to past records.",
    zone: "audit",
    icon: History,
    filters: ["auditPeriod", "dimensions"],
    capability: "scd2_audit",
  },
  backtest: {
    path: "/backtest",
    label: "Scenario Backtest",
    shows:
      "Whether the simulator would have been right: a past period predicted from what was known before it, against what happened.",
    zone: "audit",
    icon: Gauge,
    filters: ["dimensions"],
    capability: "whatif",
  },
  releases: {
    path: "/releases",
    label: "Release Diff",
    shows:
      "Whether months that were already closed changed when the data were loaded again, and which factor moved.",
    zone: "audit",
    icon: FileDiff,
    filters: ["metric", "dimensions"],
  },
  quality: {
    path: "/quality",
    label: "Data Quality & Quarantine",
    shows: "Which rows were trusted, which were set aside, and by which rule.",
    zone: "audit",
    icon: ShieldCheck,
    filters: [],
  },
  lineage: {
    path: "/lineage",
    label: "Data Lineage & Schema",
    shows: "Where every table and metric comes from, and what a change would reach.",
    zone: "audit",
    icon: Workflow,
    filters: [],
  },
  methods: {
    path: "/methods",
    label: "Methods Lab (E1–E6)",
    shows: "Why this decomposition method, checked against the alternatives and experiments.",
    zone: "audit",
    icon: FlaskConical,
    filters: ["period", "metric", "dimensions"],
  },
} as const satisfies Record<string, PageDef>;

export const PAGE_LIST: PageDef[] = Object.values(PAGES);

/** The page of a path; the router also matches a trailing slash. */
export function pageAt(pathname: string): PageDef {
  const path = pathname.replace(/(?<=.)\/+$/u, "");
  return PAGE_LIST.find((p) => p.path === path) ?? PAGES.overview;
}

export const ZONES = [
  { id: "business", label: "Business" },
  { id: "audit", label: "Audit & Lab" },
] as const;

export function isAvailable(page: PageDef, meta: MetaSchema | undefined): boolean {
  return !page.capability || !meta || meta.capabilities[page.capability];
}

/** Why the profile does not offer a page, in the profile's words. */
export function capabilityNote(page: PageDef, meta: MetaSchema): string | null {
  return page.capability ? meta.capabilities[`${page.capability}_note`] : null;
}
