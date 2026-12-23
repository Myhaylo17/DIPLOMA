import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { createQueryClient } from "@/api/queries";
import { appRoutes } from "@/routes";

/** Mounts the whole application at a URL, on the recorded API. */
export function renderApp(url = "/") {
  const router = createMemoryRouter(appRoutes, { initialEntries: [url] });
  const view = render(
    <QueryClientProvider client={createQueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...view, router };
}
