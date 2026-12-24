import { useBlastQuery } from "@/api/queries";
import type { BlastResponse } from "@/api/types";
import { useApp } from "@/state/appContext";
import { encodeRules, parseRules, unknownRules } from "./blast";

/** The rule selection of the link and the answers behind it. */
export function useBlast() {
  const { url } = useApp();
  const profile = url.profile ? { profile: url.profile } : {};
  const catalogueQuery = useBlastQuery(profile);
  // The catalogue of another profile is not shown while this one loads.
  const catalogue: BlastResponse | undefined = catalogueQuery.isPlaceholderData
    ? undefined
    : catalogueQuery.data;
  const known = catalogue?.rules.map((r) => r.code) ?? [];
  const asked = parseRules(url.get("rules"));
  const unknown = catalogue ? unknownRules(known, asked) : [];
  const picked = known.filter((code) => asked.includes(code));
  const selectionQuery = useBlastQuery({ ...profile, rules: picked }, picked.length > 0);
  const selection = picked.length > 0 ? selectionQuery.data : undefined;

  const setRules = (next: readonly string[]) => {
    url.patch({ rules: encodeRules(known, next) });
  };
  return {
    catalogueQuery,
    catalogue,
    picked,
    unknown,
    selectionQuery,
    /** The answer for the selection; the previous one while a new one is loading. */
    selection,
    updating: selectionQuery.isPlaceholderData,
    toggle: (code: string, on: boolean) => {
      setRules(on ? [...picked, code] : picked.filter((c) => c !== code));
    },
    clear: () => {
      url.patch({ rules: undefined });
    },
    keepKnown: () => {
      setRules(picked);
    },
  };
}
