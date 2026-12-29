/** Hooks of the sign-in. No token ever gets here: the cookies are for the server alone. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiPost } from "./client";
import { changeUser, forgetOwnData, ME } from "./ownData";
import type {
  AuthProviders,
  LoginRequest,
  Me,
  OtpRequest,
  OtpSent,
  OtpVerify,
  PasswordReset,
  RegisterRequest,
  User,
} from "./types";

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

/** What a code is asked for. Asking again sends the same once more. */
export type CodeRequest =
  ({ purpose: "login" | "reset" } & OtpRequest) | ({ purpose: "register" } & RegisterRequest);
/** A code that was typed, with the new password if that is what it is for. */
export type CodeAnswer =
  ({ purpose: "login" | "register" } & OtpVerify) | ({ purpose: "reset" } & PasswordReset);

const SEND = {
  login: "/auth/otp/request",
  register: "/auth/register",
  reset: "/auth/password/forgot",
};
const CHECK = {
  login: "/auth/otp/verify",
  register: "/auth/register/verify",
  reset: "/auth/password/reset",
};
/** The cache of finished requests would keep the password for minutes. */
const FORGET = { gcTime: 0 };

export const useSendCode = () =>
  useMutation({
    ...FORGET,
    mutationFn: ({ purpose, ...body }: CodeRequest) => apiPost<OtpSent>(SEND[purpose], body),
  });

export function useCheckCode() {
  const client = useQueryClient();
  return useMutation({
    ...FORGET,
    mutationFn: ({ purpose, ...body }: CodeAnswer) => apiPost<Me>(CHECK[purpose], body),
    onSuccess: (me) => changeUser(client, me),
  });
}

export function useLogin() {
  const client = useQueryClient();
  return useMutation({
    ...FORGET,
    mutationFn: (body: LoginRequest) => apiPost<Me>("/auth/login", body),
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
