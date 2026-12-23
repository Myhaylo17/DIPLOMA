import type { ReactNode } from "react";
import { Navigate, type RouteObject } from "react-router-dom";
import { DecompositionPage } from "@/features/decomposition/DecompositionPage";
import { MethodsPage } from "@/features/methods/MethodsPage";
import { OverviewPage } from "@/features/overview/OverviewPage";
import { PitPage } from "@/features/pit/PitPage";
import { QualityPage } from "@/features/quality/QualityPage";
import { WhatIfPage } from "@/features/whatif/WhatIfPage";
import { AppShell } from "@/shell/AppShell";
import { PAGES } from "@/shell/pages";

const ELEMENTS: Record<keyof typeof PAGES, ReactNode> = {
  overview: <OverviewPage />,
  tree: <DecompositionPage />,
  whatif: <WhatIfPage />,
  pit: <PitPage />,
  quality: <QualityPage />,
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
