/** Step 1 of the sign-in with a code: the address that the code goes to. */
import { useId, useRef, useState } from "react";
import { useRequestCode } from "@/api/auth";
import { Button } from "@/components/ui/button";
import { Field, waitOf } from "./parts";
import { waitText } from "./useWait";

const ADDRESS_MAX = 320;

export interface SentCode {
  email: string;
  /** Minutes that the code works for; unknown for one that was sent earlier. */
  minutes: number | null;
  /** Seconds until another one may be asked for. */
  wait: number;
}

interface EmailStepProps {
  /** The address typed before, when the person came back to correct it. */
  initial: string;
  onSent: (code: SentCode) => void;
}

export function EmailStep({ initial, onSent }: EmailStepProps) {
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const [email, setEmail] = useState(initial);
  const [refusal, setRefusal] = useState<string | null>(null);
  const request = useRequestCode();
  const wait = waitOf(request.error);

  const refocus = () => {
    field.current?.focus();
    field.current?.select();
  };
  const submit = () => {
    if (request.isPending) return;
    const address = email.trim();
    if (!address.includes("@")) {
      request.reset();
      setRefusal(address === "" ? "Enter your e-mail address." : "This is not an e-mail address.");
      refocus();
      return;
    }
    request.mutate(
      { email: address },
      {
        onSuccess: (sent) => {
          onSent({
            email: sent.email,
            minutes: Math.round(sent.expires_in_seconds / 60),
            wait: sent.resend_after_seconds,
          });
        },
        onError: refocus,
      },
    );
  };

  return (
    <form
      noValidate
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <Field
        id={id}
        ref={field}
        label="E-mail address"
        type="email"
        autoComplete="email"
        autoCapitalize="none"
        spellCheck={false}
        maxLength={ADDRESS_MAX}
        value={email}
        onChange={(event) => {
          setEmail(event.currentTarget.value);
          setRefusal(null);
          if (request.isError) request.reset();
        }}
        error={
          refusal ??
          (request.error && (
            <>
              {request.error.message}
              {wait !== null && ` You can ask again in ${waitText(wait)}.`}
            </>
          ))
        }
      />
      <Button type="submit" variant="default" size="default" className="w-full">
        {request.isPending ? "Sending…" : "Send code"}
      </Button>
      {wait !== null && (
        // The window may have been closed after a code was sent: that code still works.
        <Button
          size="default"
          className="w-full"
          onClick={() => {
            onSent({ email: email.trim(), minutes: null, wait });
          }}
        >
          I already have a code
        </Button>
      )}
    </form>
  );
}
