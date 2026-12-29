/** The address that a code goes to: to sign in with it, or to set a new password. */
import { useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  AddressField,
  addressProblem,
  HaveCodeButton,
  refusalText,
  type SentCode,
  useCodeRequest,
} from "./parts";

const INTRO = {
  login: "We send you a code to sign in with, no password needed.",
  reset: "We send a code to the address of your account. With it you choose a new password.",
};

interface EmailStepProps {
  purpose: "login" | "reset";
  /** The address typed before. */
  initial: string;
  onSent: (code: SentCode) => void;
  onBack: (email: string) => void;
}

export function EmailStep({ purpose, initial, onSent, onBack }: EmailStepProps) {
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const [email, setEmail] = useState(initial);
  const [refusal, setRefusal] = useState<string | null>(null);
  const request = useCodeRequest(onSent);
  const { resume } = request;

  const refocus = () => {
    field.current?.focus();
    field.current?.select();
  };
  const submit = () => {
    const address = email.trim();
    const problem = addressProblem(address);
    if (problem) {
      request.reset();
      setRefusal(problem);
      refocus();
      return;
    }
    request.send({ purpose, email: address }, refocus);
  };

  return (
    <form
      noValidate
      className="mt-2 space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <p id={`${id}-intro`} className="text-ink-muted">
        {INTRO[purpose]}
      </p>
      <AddressField
        id={id}
        ref={field}
        autoFocus
        describedBy={`${id}-intro`}
        value={email}
        onChange={(event) => {
          setEmail(event.currentTarget.value);
          setRefusal(null);
          if (request.error) request.reset();
        }}
        error={refusal ?? refusalText(request.error)}
      />
      <Button type="submit" variant="default" size="default" className="w-full">
        {request.isPending ? "Sending…" : "Send code"}
      </Button>
      {resume && (
        <HaveCodeButton
          onClick={() => {
            resume({ purpose, email: email.trim() });
          }}
        />
      )}
      <Button
        variant="ghost"
        className="-mx-2.5"
        onClick={() => {
          onBack(email.trim());
        }}
      >
        Back to sign in
      </Button>
    </form>
  );
}
