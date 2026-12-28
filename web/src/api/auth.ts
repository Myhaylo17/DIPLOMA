/** Hooks of the sign-in. No token ever gets here: the cookies are for the server alone. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiPost } from "./client";
import { changeUser, forgetOwnData, ME } from "./ownData";
import type { AuthProviders, Me, OtpRequest, OtpSent, OtpVerify, User } from "./types";

/**
 * Who is signed in: `null` for a guest, `undefined` until the server has answered. No page waits
 * for it. A tab that comes back to the front asks again: somebody may have signed out in another.
 */
export function useUser(): User | null | undefined {
  const { data, isError } = useQuery({
    queryKey: ME,
    queryFn: async ({ signal, client }) => {
      const me = await apiGet<Me>("/auth/me", {}, signal);
      const before = client.getQueryState<Me>(ME);
      // After a failure nobody knows whose answers there are.
      const changed = before?.data
        ? before.data.user?.id !== me.user?.id
        : (before?.errorUpdateCount ?? 0) > 0;
      if (changed) forgetOwnData(client);
      return me;
    },
    refetchOnWindowFocus: "always",
  });
  return data ? data.user : isError ? null : undefined;
}

/** The ways to sign in: the configuration of the server, so it stays while the tab is open. */
export const useProvidersQuery = () =>
  useQuery({
    queryKey: ["auth-providers"],
    queryFn: ({ signal }) => apiGet<AuthProviders>("/auth/providers", {}, signal),
    staleTime: Infinity,
  });

export const useRequestCode = () =>
  useMutation({
    mutationFn: (body: OtpRequest) => apiPost<OtpSent>("/auth/otp/request", body),
  });

export function useVerifyCode() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: OtpVerify) => apiPost<Me>("/auth/otp/verify", body),
    onSuccess: (me) => changeUser(client, me),
  });
}

/** `leave` runs between the end of the session and the forgetting: it takes own data off screen. */
export function useSignOut(leave: () => Promise<void> | void) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => apiPost<null>("/auth/logout", {}),
    onSuccess: async () => {
      await leave();
      await changeUser(client, { user: null });
    },
  });
}
