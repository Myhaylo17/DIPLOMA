/** Step 2 of the sign-in with a code: the code, or another one. */
import { useId, useRef, useState } from "react";
import { useRequestCode, useVerifyCode } from "@/api/auth";
import { Button } from "@/components/ui/button";
import type { SentCode } from "./EmailStep";
import { detail, Field, waitOf } from "./parts";
import { useWait, waitText } from "./useWait";

interface CodeStepProps {
  sent: SentCode;
  /** Number of digits. */
  length: number;
  /** No mail service is set up: the server writes the code to its log. */
  inLog: boolean;
  onBack: () => void;
}

export function CodeStep({ sent, length, inLog, onBack }: CodeStepProps) {
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const [code, setCode] = useState("");
  const [refusal, setRefusal] = useState<string | null>(null);
  const [minutes, setMinutes] = useState(sent.minutes);
  const { left, start } = useWait(sent.wait);
  const verify = useVerifyCode();
  const again = useRequestCode();
  const { email } = sent;

  const refocus = () => {
    field.current?.focus();
    field.current?.select();
  };
  const clear = () => {
    setRefusal(null);
    if (verify.isError) verify.reset();
  };
  const submit = () => {
    if (verify.isPending || verify.isSuccess) return;
    if (code.length < length) {
      verify.reset();
      setRefusal(`Enter the ${length} digits of the code.`);
      refocus();
      return;
    }
    // When it works, the window closes by itself: the person is known from then on.
    verify.mutate({ email, code }, { onError: refocus });
  };
  const resend = () => {
    if (left > 0 || again.isPending) return;
    clear();
    again.mutate(
      { email },
      {
        onSuccess: (next) => {
          setCode("");
          setMinutes(Math.round(next.expires_in_seconds / 60));
          start(next.resend_after_seconds);
          field.current?.focus();
        },
        onError: (error) => {
          start(waitOf(error) ?? 0);
        },
      },
    );
  };

  const attempts = detail(verify.error, "attempts_left");
  const life = minutes === null ? "" : ` It works for ${minutes} minutes.`;
  return (
    <form
      noValidate
      className="mt-2 space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <p role="status" className="sr-only">
        {again.isSuccess && `A new code was sent.${life}`}
      </p>
      <p id={`${id}-sent`} className="wrap-anywhere text-ink-muted">
        {inLog ? (
          <>
            This server sends no e-mail. The code for <b className="text-ink">{email}</b> is in the
            log of the server.
          </>
        ) : (
          <>
            {minutes === null ? "Enter the code sent to" : "We have sent a code to"}{" "}
            <b className="text-ink">{email}</b>.
          </>
        )}
        {life}
      </p>
      <Field
        id={id}
        ref={field}
        label={`${length}-digit code`}
        describedBy={`${id}-sent`}
        inputMode="numeric"
        autoComplete="one-time-code"
        className="h-11 text-center font-mono text-lg tracking-[0.4em] max-sm:text-lg"
        value={code}
        onChange={(event) => {
          // A pasted code may come with spaces or a hyphen.
          setCode(event.currentTarget.value.replace(/\D/gu, "").slice(0, length));
          clear();
        }}
        error={
          refusal ??
          (verify.error && (
            <>
              {verify.error.message}
              {attempts !== null &&
                ` ${attempts} ${attempts === 1 ? "attempt is" : "attempts are"} left.`}
            </>
          ))
        }
      />
      <Button type="submit" variant="default" size="default" className="w-full">
        {verify.isPending ? "Signing in…" : "Sign in"}
      </Button>
      <div className="-mx-2.5 flex flex-wrap items-center justify-between gap-x-2">
        {/* Not `disabled`: the focus would be lost. The seconds are seen, but not read out. */}
        <Button
          variant="ghost"
          aria-disabled={left > 0 || again.isPending}
          className="text-accent aria-disabled:cursor-default aria-disabled:bg-transparent aria-disabled:text-ink-muted"
          onClick={resend}
        >
          {again.isPending
            ? "Sending…"
            : left > 0
              ? `Send a new code in ${waitText(left)}`
              : "Send a new code"}
        </Button>
        <Button variant="ghost" onClick={onBack}>
          Use another address
        </Button>
      </div>
      {again.error && (
        <p role="alert" className="text-sm text-negative">
          {again.error.message}
        </p>
      )}
    </form>
  );
}
