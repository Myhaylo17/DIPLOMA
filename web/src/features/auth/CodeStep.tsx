/** The code from the mail, with the new password if it is for one, or another code. */
import { useId, useRef, useState } from "react";
import { useCheckCode, useSendCode } from "@/api/auth";
import { hasCode } from "@/api/client";
import type { AuthProviders } from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  detail,
  Field,
  PasswordField,
  passwordHint,
  passwordProblem,
  type SentCode,
  waitOf,
} from "./parts";
import { useWait, waitText } from "./useWait";

const SUBMIT = {
  login: "Sign in",
  register: "Confirm and sign in",
  reset: "Set password and sign in",
};

interface CodeStepProps {
  sent: SentCode;
  setup: AuthProviders | undefined;
  onBack: () => void;
}

export function CodeStep({ sent, setup, onBack }: CodeStepProps) {
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const secret = useRef<HTMLInputElement>(null);
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [shown, setShown] = useState(false);
  const [refusal, setRefusal] = useState<{ code?: string | null; password?: string | null }>({});
  const [minutes, setMinutes] = useState(sent.minutes);
  const { left, start } = useWait(sent.wait);
  const verify = useCheckCode();
  const again = useSendCode();
  const { purpose, email } = sent.request;
  const length = setup?.code_length ?? 6;
  // No mail service is set up: the server writes the code to its log.
  const inLog = setup?.email_delivery === "console";
  const reset = purpose === "reset";
  const weak = hasCode(verify.error, "weak_password");

  const clear = () => {
    setRefusal({});
    if (verify.isError) verify.reset();
  };
  const submit = () => {
    if (verify.isPending || verify.isSuccess) return;
    clear();
    const wrong = {
      code: code.length < length ? `Enter the ${length} digits of the code.` : null,
      password: reset ? passwordProblem(password, setup) : null,
    };
    if (wrong.code || wrong.password) {
      setRefusal(wrong);
      (wrong.code ? field : secret).current?.focus();
      return;
    }
    // When it works, the window closes by itself: the person is known from then on.
    verify.mutate(
      reset ? { purpose, email, code, new_password: password } : { purpose, email, code },
      {
        onError: (error) => {
          const input = hasCode(error, "weak_password") ? secret : field;
          input.current?.focus();
          input.current?.select();
        },
      },
    );
  };
  const resend = () => {
    if (left > 0 || again.isPending) return;
    clear();
    again.mutate(sent.request, {
      onSuccess: (next) => {
        setCode("");
        setMinutes(Math.round(next.expires_in_seconds / 60));
        start(next.resend_after_seconds);
        field.current?.focus();
      },
      onError: (error) => {
        start(waitOf(error) ?? 0);
      },
    });
  };

  const attempts = detail(verify.error, "attempts_left");
  const life = minutes === null ? "" : ` It works for ${minutes} minutes.`;
  const address = <b className="text-ink">{email}</b>;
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
        {inLog && "This server sends no e-mail. "}
        {/* Nobody learns here whether there is an account. */}
        {reset && <>If there is an account for {address}, </>}
        {inLog ? (
          reset ? (
            "the code is in the log of the server."
          ) : (
            <>The code for {address} is in the log of the server.</>
          )
        ) : reset ? (
          "we have sent it a code."
        ) : (
          <>
            {minutes === null ? "Enter the code sent to" : "We have sent a code to"} {address}.
          </>
        )}
        {life}
      </p>
      {reset && (
        // Tells a password manager whose new password this is.
        <input type="text" autoComplete="username" value={email} readOnly hidden />
      )}
      <Field
        id={id}
        ref={field}
        label={`${length}-digit code`}
        autoFocus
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
          refusal.code ??
          (!weak && verify.error && (
            <>
              {verify.error.message}
              {attempts !== null &&
                ` ${attempts} ${attempts === 1 ? "attempt is" : "attempts are"} left.`}
            </>
          ))
        }
      />
      {reset && (
        <PasswordField
          id={`${id}-password`}
          ref={secret}
          label="New password"
          autoComplete="new-password"
          hint={passwordHint(setup)}
          shown={shown}
          onShow={setShown}
          value={password}
          onChange={(event) => {
            setPassword(event.currentTarget.value);
            clear();
          }}
          error={refusal.password ?? (weak && verify.error?.message)}
        />
      )}
      <Button type="submit" variant="default" size="default" className="w-full">
        {verify.isPending ? "Signing in…" : SUBMIT[purpose]}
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
