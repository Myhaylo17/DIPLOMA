import type { ReactNode } from "react";
import { Navigate, type RouteObject } from "react-router-dom";
import { BacktestPage } from "@/features/backtest/BacktestPage";
import { DecompositionPage } from "@/features/decomposition/DecompositionPage";
import { LineagePage } from "@/features/lineage/LineagePage";
import { MethodsPage } from "@/features/methods/MethodsPage";
import { OverviewPage } from "@/features/overview/OverviewPage";
import { PitPage } from "@/features/pit/PitPage";
import { QualityPage } from "@/features/quality/QualityPage";
import { ReleasesPage } from "@/features/releases/ReleasesPage";
import { ScenarioComparisonPage } from "@/features/scenarios/ScenarioComparisonPage";
import { WhatIfPage } from "@/features/whatif/WhatIfPage";
import { AppShell } from "@/shell/AppShell";
import { PAGES } from "@/shell/pages";

const ELEMENTS: Record<keyof typeof PAGES, ReactNode> = {
  overview: <OverviewPage />,
  tree: <DecompositionPage />,
  whatif: <WhatIfPage />,
  compare: <ScenarioComparisonPage />,
  pit: <PitPage />,
  backtest: <BacktestPage />,
  releases: <ReleasesPage />,
  quality: <QualityPage />,
  lineage: <LineagePage />,
  methods: <MethodsPage />,
};

/** The whole route table; tests mount it on a memory router. */
export const appRoutes: RouteObject[] = [
  {
    element: <AppShell />,
    children: [
      ...(Object.keys(ELEMENTS) as (keyof typeof PAGES)[]).map((id) => ({
        path: PAGES[id].path,
        element: ELEMENTS[id],
      })),
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
];
