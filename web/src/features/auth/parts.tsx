/** Small pieces that the steps of the sign-in window share. */
import { Eye, EyeOff } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";
import { type CodeRequest, useSendCode } from "@/api/auth";
import { ApiError, hasCode } from "@/api/client";
import type { AuthProviders } from "@/api/types";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { waitText } from "./useWait";

const ADDRESS_MAX = 320;

/** A number that the API put into the details of an error. */
export function detail(error: unknown, name: string): number | null {
  const value = error instanceof ApiError ? error.details[name] : undefined;
  return typeof value === "number" ? value : null;
}

/** How long the server wants us to wait before the next try; `null` if that is not the trouble. */
export const waitOf = (error: unknown): number | null =>
  hasCode(error, "otp_rate_limited", "login_rate_limited")
    ? (detail(error, "retry_after_seconds") ?? 60)
    : null;

/** What the server said, and when it is worth trying again. */
export function refusalText(error: Error | null): string | null {
  if (!error) return null;
  const wait = waitOf(error);
  if (wait === null) return error.message;
  const again = hasCode(error, "otp_rate_limited") ? "ask" : "try";
  return `${error.message} You can ${again} again in ${waitText(wait)}.`;
}

/** What is wrong with an address, as far as it can be seen here. */
export function addressProblem(address: string): string | null {
  if (address === "") return "Enter your e-mail address.";
  return address.includes("@") ? null : "This is not an e-mail address.";
}

/** What is wrong with a new password. The server counts the same way and has the last word. */
export function passwordProblem(password: string, setup: AuthProviders | undefined): string | null {
  if (password === "") return "Enter a password.";
  if (!setup) return null;
  const { length } = Array.from(password.normalize("NFKC"));
  if (length < setup.password_min_length)
    return `The password needs at least ${setup.password_min_length} characters.`;
  if (length > setup.password_max_length)
    return `The password may have at most ${setup.password_max_length} characters.`;
  return null;
}

/** A code that is on its way. */
export interface SentCode {
  /** What was asked for; the same again gives another code. */
  request: CodeRequest;
  /** Minutes that the code works for; unknown for one that was sent earlier. */
  minutes: number | null;
  /** Seconds until another one may be asked for. */
  wait: number;
}

/** Asks for a code and goes on to the step where it is typed. */
export function useCodeRequest(onSent: (code: SentCode) => void) {
  const { mutate, error, isPending, reset } = useSendCode();
  const wait = hasCode(error, "otp_rate_limited") ? waitOf(error) : null;
  return {
    error,
    isPending,
    reset,
    send: (request: CodeRequest, onError?: (error: Error) => void) => {
      if (isPending) return;
      mutate(request, {
        onSuccess: (sent) => {
          onSent({
            request: { ...request, email: sent.email },
            minutes: Math.round(sent.expires_in_seconds / 60),
            wait: sent.resend_after_seconds,
          });
        },
        ...(onError ? { onError } : {}),
      });
    },
    /** The window may have been closed after a code was sent: that code still works. */
    resume:
      wait === null
        ? null
        : (request: CodeRequest) => {
            onSent({ request, minutes: null, wait });
          },
  };
}

export function HaveCodeButton({ onClick }: { onClick: () => void }) {
  return (
    <Button size="default" className="w-full" onClick={onClick}>
      I already have a code
    </Button>
  );
}

interface FieldProps extends ComponentProps<"input"> {
  id: string;
  label: string;
  /** Ids of the texts that explain the field. */
  describedBy?: string | undefined;
  /** One line under the field. */
  hint?: string | undefined;
  /** What is wrong; read out when it appears and again together with the field. */
  error?: ReactNode;
  /** A control inside the box, at its end. */
  end?: ReactNode;
}

export function Field({
  id,
  label,
  describedBy,
  hint,
  error,
  end,
  className,
  ...input
}: FieldProps) {
  const errorId = `${id}-error`;
  const hintId = `${id}-hint`;
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
      </label>
      <div className="relative">
        <input
          id={id}
          required
          aria-invalid={Boolean(error)}
          aria-describedby={[describedBy, hint && hintId, error ? errorId : undefined]
            .filter(Boolean)
            .join(" ")}
          className={cn(
            "h-9 w-full rounded border border-line-strong bg-surface px-2.5 text-sm aria-invalid:border-negative max-sm:text-base",
            className,
          )}
          {...input}
        />
        {end}
      </div>
      {hint && (
        <p id={hintId} className="text-xs text-ink-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={errorId} role="alert" className="text-sm wrap-anywhere text-negative">
          {error}
        </p>
      )}
    </div>
  );
}

export const AddressField = (props: Omit<FieldProps, "label">) => (
  <Field
    label="E-mail address"
    type="email"
    autoComplete="username"
    autoCapitalize="none"
    spellCheck={false}
    maxLength={ADDRESS_MAX}
    {...props}
  />
);

interface PasswordFieldProps extends FieldProps {
  shown: boolean;
  /** Without it the field has no button and follows another one. */
  onShow?: (shown: boolean) => void;
}

export function PasswordField({ shown, onShow, className, ...field }: PasswordFieldProps) {
  const Icon = shown ? EyeOff : Eye;
  return (
    <Field
      type={shown ? "text" : "password"}
      autoCapitalize="none"
      spellCheck={false}
      className={cn(onShow && "pr-10", className)}
      end={
        onShow && (
          <Button
            variant="ghost"
            size="icon"
            aria-label={shown ? "Hide password" : "Show password"}
            className="absolute top-0.5 right-0.5"
            onClick={() => {
              onShow(!shown);
            }}
          >
            <Icon aria-hidden className="size-4" />
          </Button>
        )
      }
      {...field}
    />
  );
}

/** For a new password: how long it has to be. */
export const passwordHint = (setup: AuthProviders | undefined): string | undefined =>
  setup && `At least ${setup.password_min_length} characters, for example four words.`;
