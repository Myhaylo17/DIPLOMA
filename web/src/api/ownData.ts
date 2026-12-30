/**
 * Who is signed in, and what only that person may see: the list of workspaces, the builds and every
 * answer about an own workspace. All of it goes when the person changes, so that the next one in
 * the same tab never sees it (ADR-0028).
 */
import type { Query, QueryClient } from "@tanstack/react-query";
import type { Me } from "./types";

export const ME = ["me"];
export const WORKSPACES = ["workspaces"];
const JOB = "ingest-job";
export const ingestJobKey = (id: string) => [JOB, id];

/** An uploaded data set, by the form of its id. Only its owner can open it. */
export const isOwnProfile = (profile: string | undefined): boolean =>
  profile?.startsWith("ws_") ?? false;

/** Profile a cached answer belongs to; `undefined` is the default profile. */
export function profileOf({ queryKey: [endpoint, scope] }: Query): string | undefined {
  // An explain key names its profile itself: `kind:...:p=<profile>:...:n=<node>`.
  if (endpoint === "explain") return /:p=([^:]+)/u.exec(String(scope))?.[1];
  if (typeof scope === "object" && scope !== null) return (scope as { profile?: string }).profile;
  return typeof scope === "string" ? scope : undefined;
}

/** Forgets every answer that depends on the person; what is on screen is asked for again. */
export function forgetOwnData(client: QueryClient): void {
  // A build belongs to a window that closes together with the session: nothing asks for it again.
  client.removeQueries({ queryKey: [JOB] });
  const predicate = (q: Query) => q.queryKey[0] === WORKSPACES[0] || isOwnProfile(profileOf(q));
  client.removeQueries({ type: "inactive", predicate });
  void client.resetQueries({ predicate });
}

/** Another person, or nobody. A question about it that is still open would bring the old one back. */
export async function changeUser(client: QueryClient, me: Me): Promise<void> {
  await client.cancelQueries({ queryKey: ME });
  client.setQueryData<Me>(ME, me);
  forgetOwnData(client);
}

/** Asks again who is signed in, unless nobody is: a refusal may mean that the session ended. */
export function askWhoIsSignedIn(client: QueryClient): void {
  if (!client.getQueryData<Me>(ME)?.user) return;
  void client.invalidateQueries({ queryKey: ME }, { cancelRefetch: false });
}

/** The server no longer knows the session: it was ended in another tab, or it is too old. */
export function endSession(client: QueryClient): void {
  if (client.getQueryData<Me>(ME)?.user === null) return;
  void changeUser(client, { user: null });
}
