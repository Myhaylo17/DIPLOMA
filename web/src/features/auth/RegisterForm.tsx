/** A new account: it exists once the code that is sent to the address comes back. */
import { useId, useRef, useState } from "react";
import { hasCode } from "@/api/client";
import type { AuthProviders } from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  AddressField,
  addressProblem,
  Field,
  HaveCodeButton,
  PasswordField,
  passwordHint,
  passwordProblem,
  refusalText,
  type SentCode,
  useCodeRequest,
} from "./parts";

const NAME_MAX = 120;

interface RegisterFormProps {
  email: string;
  onEmail: (email: string) => void;
  setup: AuthProviders | undefined;
  onSent: (code: SentCode) => void;
}

type Problems = Partial<Record<"email" | "password" | "again", string | null>>;

export function RegisterForm({ email, onEmail, setup, onSent }: RegisterFormProps) {
  const id = useId();
  const address = useRef<HTMLInputElement>(null);
  const secret = useRef<HTMLInputElement>(null);
  const repeated = useRef<HTMLInputElement>(null);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [shown, setShown] = useState(false);
  const [problems, setProblems] = useState<Problems>({});
  const request = useCodeRequest(onSent);
  const { resume } = request;
  const weak = hasCode(request.error, "weak_password");

  const clear = (field: keyof Problems) => {
    setProblems((old) => ({ ...old, [field]: null }));
    if (request.error) request.reset();
  };
  const registration = {
    purpose: "register" as const,
    email: email.trim(),
    password,
    display_name: name.trim() || null,
  };
  const submit = () => {
    const found: Problems = {
      email: addressProblem(email.trim()),
      password: passwordProblem(password, setup),
      again: again === password ? null : "The two passwords are not the same.",
    };
    setProblems(found);
    const first =
      (found.email && address) || (found.password && secret) || (found.again && repeated);
    if (first) {
      if (request.error) request.reset();
      first.current?.focus();
      return;
    }
    request.send(registration, (error) => {
      (hasCode(error, "weak_password") ? secret : address).current?.focus();
    });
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
        id={`${id}-name`}
        label="Name (optional)"
        required={false}
        autoComplete="name"
        maxLength={NAME_MAX}
        value={name}
        onChange={(event) => {
          setName(event.currentTarget.value);
        }}
      />
      <AddressField
        id={`${id}-email`}
        ref={address}
        value={email}
        onChange={(event) => {
          onEmail(event.currentTarget.value);
          clear("email");
        }}
        error={problems.email ?? (!weak && refusalText(request.error))}
      />
      <PasswordField
        id={`${id}-password`}
        ref={secret}
        label="Password"
        autoComplete="new-password"
        hint={passwordHint(setup)}
        shown={shown}
        onShow={setShown}
        value={password}
        onChange={(event) => {
          setPassword(event.currentTarget.value);
          clear("password");
        }}
        error={problems.password ?? (weak && refusalText(request.error))}
      />
      <PasswordField
        id={`${id}-again`}
        ref={repeated}
        label="Confirm password"
        autoComplete="new-password"
        shown={shown}
        value={again}
        onChange={(event) => {
          setAgain(event.currentTarget.value);
          clear("again");
        }}
        error={problems.again}
      />
      <Button type="submit" variant="default" size="default" className="w-full">
        {request.isPending ? "Sending…" : "Create account"}
      </Button>
      {resume && (
        <HaveCodeButton
          onClick={() => {
            resume(registration);
          }}
        />
      )}
    </form>
  );
}
