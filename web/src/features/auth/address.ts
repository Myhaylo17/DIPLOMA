/** What the address says about signing in, and the address to come back to from a provider. */
import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import type { UrlState } from "@/state/urlState";

const AFTER = "after";
const ERROR = "auth_error";
const UPLOAD = "upload";
/** The server takes nothing longer and would lead to the first page instead. */
const NEXT_MAX = 2000;

export interface AuthReturn {
  /** The upload was asked for before the sign-in and goes on after it. */
  upload: boolean;
  /** Code of the reason why the provider did not sign the person in. */
  error: string | null;
}

/** Reads what a provider left in the address when the application was opened, and removes it. */
export function useAuthReturn({ get, patch }: UrlState): AuthReturn {
  const [back] = useState(() => ({ upload: get(AFTER) === UPLOAD, error: get(ERROR) ?? null }));
  const there = get(AFTER) !== undefined || get(ERROR) !== undefined;
  useEffect(() => {
    if (there) patch({ [AFTER]: undefined, [ERROR]: undefined }, { replace: true });
  }, [there, patch]);
  return back;
}

/** This page with its filters, as a provider has to bring the person back to it. */
export function useNextAddress(upload: boolean): string {
  const { pathname, search } = useLocation();
  const params = new URLSearchParams(search);
  params.delete(ERROR);
  params.delete(AFTER);
  if (upload) params.set(AFTER, UPLOAD);
  const address = () => (params.size > 0 ? `${pathname}?${params}` : pathname);
  if (address().length > NEXT_MAX) {
    // Too much is selected to carry it all: the data set and the task matter most.
    for (const name of [...params.keys()]) {
      if (name !== "profile" && name !== AFTER) params.delete(name);
    }
  }
  return address();
}
