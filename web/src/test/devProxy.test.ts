/** The development server in front of the API. `tests/api/test_auth_setup.py` has the other half. */
import { expect, it } from "vitest";
import config from "../../vite.config";

it("passes the host of the page on, so signing in works on every port", () => {
  // The short form of Vite, a plain address, would replace the host: 403 for every POST.
  expect(config.server?.proxy).toMatchObject({ "/api": { changeOrigin: false } });
});
