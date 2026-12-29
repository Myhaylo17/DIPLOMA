/** Sign in or create an account: password, provider or a code by e-mail (ADR-0028, ADR-0029). */
import { Tabs } from "radix-ui";
import { type ReactNode, useState } from "react";
import { useProvidersQuery } from "@/api/auth";
import { oauthStartUrl } from "@/api/client";
import type { AuthProvider } from "@/api/types";
import { Modal } from "@/components/Modal";
import { LoadingState } from "@/components/QueryState";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useNextAddress } from "./address";
import { CodeStep } from "./CodeStep";
import { EmailStep } from "./EmailStep";
import type { SentCode } from "./parts";
import { RegisterForm } from "./RegisterForm";
import { SignInForm } from "./SignInForm";

/** What the address says after a provider sent the person back without signing them in. */
const FAILURES = new Map([
  ["access_denied", "The sign-in was cancelled. Try again or choose another way."],
  ["sign_in_expired", "The sign-in took too long or was started in another window. Try again."],
  [
    "provider_error",
    "The provider did not confirm the sign-in. Try again or use your e-mail address.",
  ],
]);

/** The letters of the providers, in the colour of the text. */
const LOGOS: Partial<Record<AuthProvider["id"], string>> = {
  google:
    "M12.48 10.92v3.28h7.84c-.24 1.84-.853 3.187-1.787 4.133-1.147 1.147-2.933 2.4-6.053 2.4-4.827 0-8.6-3.893-8.6-8.72s3.773-8.72 8.6-8.72c2.6 0 4.507 1.027 5.907 2.347l2.307-2.307C18.747 1.44 16.133 0 12.48 0 5.867 0 .307 5.387.307 12s5.56 12 12.173 12c3.573 0 6.267-1.173 8.373-3.36 2.16-2.16 2.84-5.213 2.84-7.667 0-.76-.053-1.467-.173-2.053H12.48z",
  facebook:
    "M9.101 23.691v-7.98H6.627v-3.667h2.474v-1.58c0-4.085 1.848-5.978 5.858-5.978.401 0 .955.042 1.468.103a8.68 8.68 0 0 1 1.141.195v3.325a8.623 8.623 0 0 0-.653-.036 26.805 26.805 0 0 0-.733-.009c-.707 0-1.259.096-1.675.309a1.686 1.686 0 0 0-.679.622c-.258.42-.374.995-.374 1.752v1.297h3.919l-.386 2.103-.287 1.564h-3.246v8.245C19.396 23.238 24 18.179 24 12.044c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.628 3.874 10.35 9.101 11.647Z",
};

function ProviderLinks({ providers, next }: { providers: AuthProvider[]; next: string }) {
  if (providers.length === 0) return null;
  return (
    <>
      <div className="space-y-2">
        {providers.map(({ id, label }) => (
          // A real navigation: the page of the provider replaces the application.
          <a
            key={id}
            href={oauthStartUrl(id, next)}
            className={cn(buttonVariants({ size: "default" }), "flex")}
          >
            <svg aria-hidden viewBox="0 0 24 24" className="size-4 shrink-0 fill-current">
              <path d={LOGOS[id]} />
            </svg>
            Continue with {label}
          </a>
        ))}
      </div>
      <div className="flex items-center gap-3 text-xs text-ink-muted">
        <span className="h-px flex-1 bg-line" />
        or
        <span className="h-px flex-1 bg-line" />
      </div>
    </>
  );
}

interface SignInWindowProps {
  /** Why it is worth it, in one or two sentences. */
  reason: ReactNode;
  /** Code of a sign-in with a provider that did not work. */
  failure?: string | null;
  /** Opens the upload after a provider brought the person back. */
  upload?: boolean;
  onClose: () => void;
  onCloseAutoFocus: (event: Event) => void;
}

type Tab = "in" | "up";
/** The two forms, or one of the steps that follow them. */
type Step = "forms" | "code" | "login" | "reset";

const TABS: { value: Tab; label: string }[] = [
  { value: "in", label: "Sign in" },
  { value: "up", label: "Create account" },
];

function titleOf(step: Step, tab: Tab, sent: SentCode | null): string {
  const purpose = step === "code" ? sent?.request.purpose : step;
  if (purpose === "reset") return "Reset password";
  return purpose === "register" || (purpose === "forms" && tab === "up")
    ? "Create account"
    : "Sign in";
}

/** Whoever shows it takes it away as soon as somebody is signed in. */
export function SignInWindow({
  reason,
  failure = null,
  upload = false,
  onClose,
  onCloseAutoFocus,
}: SignInWindowProps) {
  const next = useNextAddress(upload);
  const providers = useProvidersQuery();
  const [tab, setTab] = useState<Tab>("in");
  const [step, setStep] = useState<Step>("forms");
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState<SentCode | null>(null);
  /** The arrow keys go on through the tabs, so the focus stays on them. */
  const [onTabs, setOnTabs] = useState(false);
  const setup = providers.data;
  const show = (next: Step) => {
    setOnTabs(false);
    setStep(next);
  };
  const onSent = (code: SentCode) => {
    setEmail(code.request.email);
    setSent(code);
    show("code");
  };
  const oauth = setup?.providers.filter((p) => p.kind === "oauth") ?? [];
  return (
    <Modal
      open
      size="tall"
      title={titleOf(step, tab, sent)}
      hint={step === "forms" ? <span className="text-sm">{reason}</span> : undefined}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      onCloseAutoFocus={onCloseAutoFocus}
    >
      {step === "code" && sent && (
        <CodeStep
          sent={sent}
          setup={setup}
          onBack={() => {
            const { purpose } = sent.request;
            setSent(null);
            show(purpose === "register" ? "forms" : purpose);
          }}
        />
      )}
      {(step === "login" || step === "reset") && (
        <EmailStep
          purpose={step}
          initial={email}
          onSent={onSent}
          onBack={(typed) => {
            setEmail(typed);
            show("forms");
          }}
        />
      )}
      {step === "forms" && (
        <div className="mt-4 space-y-4">
          {failure !== null && (
            <p
              role="alert"
              className="rounded border border-negative/30 bg-negative-tint px-3 py-2 text-negative"
            >
              {FAILURES.get(failure) ?? "The sign-in did not work. Try again."}
            </p>
          )}
          {providers.isPending ? (
            <LoadingState height={240} />
          ) : (
            // Without the list the address and the password are still there: every server has them.
            <Tabs.Root
              value={tab}
              onValueChange={(value) => {
                setOnTabs(true);
                setTab(value as Tab);
              }}
            >
              <Tabs.List
                aria-label="Account"
                className="mb-4 grid grid-cols-2 rounded-md border border-line bg-sunken p-1"
              >
                {TABS.map(({ value, label }) => (
                  <Tabs.Trigger
                    key={value}
                    value={value}
                    className="h-8 rounded border border-transparent text-sm font-medium text-ink-muted hover:text-ink data-[state=active]:border-line data-[state=active]:bg-surface data-[state=active]:text-ink data-[state=active]:shadow-xs"
                  >
                    {label}
                  </Tabs.Trigger>
                ))}
              </Tabs.List>
              <Tabs.Content value="in" className="space-y-4">
                <ProviderLinks providers={oauth} next={next} />
                <SignInForm
                  email={email}
                  onEmail={setEmail}
                  autoFocus={!onTabs}
                  onSent={onSent}
                  onForgot={() => {
                    show("reset");
                  }}
                  onOneTimeCode={() => {
                    show("login");
                  }}
                />
              </Tabs.Content>
              <Tabs.Content value="up" className="space-y-4">
                <ProviderLinks providers={oauth} next={next} />
                <RegisterForm email={email} onEmail={setEmail} setup={setup} onSent={onSent} />
              </Tabs.Content>
            </Tabs.Root>
          )}
        </div>
      )}
    </Modal>
  );
}
