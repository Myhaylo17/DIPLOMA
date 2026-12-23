import { Navigate, type RouteObject } from "react-router-dom";
import { EmptyState } from "@/components/QueryState";
import { AppShell } from "@/shell/AppShell";
import { PAGES } from "@/shell/pages";

/** The whole route table; tests mount it on a memory router. */
export const appRoutes: RouteObject[] = [
  {
    element: <AppShell />,
    children: [
      ...Object.values(PAGES).map((page) => ({
        path: page.path,
        element: <EmptyState title={page.label} />,
      })),
      { path: "*", element: <Navigate to="/" replace /> },
    ],
  },
];
