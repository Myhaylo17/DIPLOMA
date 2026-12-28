import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { createQueryClient } from "@/api/queries";
import { appRoutes } from "@/routes";

/** Mounts the whole application at a URL, on the recorded API. */
export function renderApp(url = "/") {
  const router = createMemoryRouter(appRoutes, { initialEntries: [url] });
  const client = createQueryClient();
  const view = render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...view, router, client };
}

/** Picks an option of one of our drop-downs, found by the start of its name. */
export async function choose(user: UserEvent, label: string, option: string | RegExp) {
  await user.click(await screen.findByRole("combobox", { name: new RegExp(`^${label}`) }));
  await user.click(await screen.findByRole("option", { name: option }));
}
