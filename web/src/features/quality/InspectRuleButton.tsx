import { useApp } from "@/state/appContext";

/** Puts a rule into the link and brings the quarantine into view. */
export function InspectRuleButton({ code }: { code: string }) {
  const { url } = useApp();
  return (
    <button
      type="button"
      aria-label={`Inspect ${code}`}
      className="rounded-xs text-accent hover:underline"
      onClick={() => {
        url.patch({ rule_code: code });
        document.getElementById("quarantine")?.scrollIntoView({ block: "start" });
      }}
    >
      Inspect
    </button>
  );
}
