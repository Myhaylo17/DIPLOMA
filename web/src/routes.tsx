import type { ReactNode } from "react";
import { Navigate, type RouteObject } from "react-router-dom";
import { EmptyState } from "@/components/QueryState";
import { DecompositionPage } from "@/features/decomposition/DecompositionPage";
import { OverviewPage } from "@/features/overview/OverviewPage";
import { WhatIfPage } from "@/features/whatif/WhatIfPage";
import { AppShell } from "@/shell/AppShell";
import { PAGES } from "@/shell/pages";

const ELEMENTS: Record<keyof typeof PAGES, ReactNode> = {
  overview: <OverviewPage />,
  tree: <DecompositionPage />,
  whatif: <WhatIfPage />,
  pit: <EmptyState title="In progress" />,
  quality: <EmptyState title="In progress" />,
  methods: <EmptyState title="In progress" />,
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
