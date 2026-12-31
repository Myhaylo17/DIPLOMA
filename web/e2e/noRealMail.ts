/** A server that already runs is reused, and it may send real mail: the tests must not use it. */
import type { FullConfig } from "@playwright/test";

export default async function noRealMail(config: FullConfig): Promise<void> {
  const { baseURL } = config.projects[0]?.use ?? {};
  const answer = await fetch(new URL("/api/v1/auth/providers", baseURL));
  const setup = (await answer.json()) as { email_delivery: string; providers: { kind: string }[] };
  if (setup.email_delivery !== "console" || setup.providers.some((p) => p.kind === "oauth"))
    throw new Error(
      "The API that is running has a mail service or a provider in its .env. Stop it, and the " +
        "tests start one of their own.",
    );
}
