/** An address and its password. */
import { useId, useRef, useState } from "react";
import { useLogin } from "@/api/auth";
import { hasCode } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  AddressField,
  addressProblem,
  HaveCodeButton,
  PasswordField,
  refusalText,
  type SentCode,
  useCodeRequest,
} from "./parts";

interface SignInFormProps {
  email: string;
  onEmail: (email: string) => void;
  autoFocus: boolean;
  onSent: (code: SentCode) => void;
  onForgot: () => void;
  onOneTimeCode: () => void;
}

export function SignInForm({
  email,
  onEmail,
  autoFocus,
  onSent,
  onForgot,
  onOneTimeCode,
}: SignInFormProps) {
  const id = useId();
  const address = useRef<HTMLInputElement>(null);
  const secret = useRef<HTMLInputElement>(null);
  const [password, setPassword] = useState("");
  const [shown, setShown] = useState(false);
  const [refusal, setRefusal] = useState<{ email?: string | null; password?: string }>({});
  const login = useLogin();
  const confirm = useCodeRequest(onSent);
  const { resume } = confirm;
  const unconfirmed = hasCode(login.error, "email_not_verified");
  const badAddress = hasCode(login.error, "invalid_email");

  const clear = () => {
    setRefusal({});
    if (login.isError) login.reset();
    if (confirm.error) confirm.reset();
  };
  const submit = () => {
    if (login.isPending || login.isSuccess) return;
    clear();
    const wrong = addressProblem(email.trim());
    if (wrong || password === "") {
      setRefusal({ email: wrong, ...(password === "" && { password: "Enter your password." }) });
      (wrong ? address : secret).current?.focus();
      return;
    }
    // When it works, the window closes by itself: the person is known from then on.
    login.mutate(
      { email: email.trim(), password },
      {
        onError: (error) => {
          const field = hasCode(error, "invalid_email") ? address : secret;
          field.current?.focus();
          field.current?.select();
        },
      },
    );
  };
  const registration = { purpose: "register" as const, email: email.trim(), password };

  return (
    <form
      noValidate
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <AddressField
        id={`${id}-email`}
        ref={address}
        autoFocus={autoFocus}
        value={email}
        onChange={(event) => {
          onEmail(event.currentTarget.value);
          clear();
        }}
        error={refusal.email ?? (badAddress && refusalText(login.error))}
      />
      <PasswordField
        id={`${id}-password`}
        ref={secret}
        label="Password"
        autoComplete="current-password"
        shown={shown}
        onShow={setShown}
        value={password}
        onChange={(event) => {
          setPassword(event.currentTarget.value);
          clear();
        }}
        error={refusal.password ?? (!badAddress && refusalText(confirm.error ?? login.error))}
      />
      <Button type="submit" variant="default" size="default" className="w-full">
        {login.isPending ? "Signing in…" : "Sign in"}
      </Button>
      {unconfirmed && (
        <Button
          size="default"
          className="w-full"
          onClick={() => {
            confirm.send(registration);
          }}
        >
          {confirm.isPending ? "Sending…" : "Send a code to confirm the address"}
        </Button>
      )}
      {resume && (
        <HaveCodeButton
          onClick={() => {
            resume(registration);
          }}
        />
      )}
      <div className="-mx-2.5 flex flex-wrap items-center justify-between gap-x-2">
        <Button variant="ghost" className="text-accent" onClick={onForgot}>
          Forgot password?
        </Button>
        <Button variant="ghost" onClick={onOneTimeCode}>
          Sign in with a one-time code
        </Button>
      </div>
    </form>
  );
}
