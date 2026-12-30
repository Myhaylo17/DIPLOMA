import { LogIn } from "lucide-react";
import { useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Button, buttonVariants } from "@/components/ui/button";
import { returnFocus } from "./focus";
import { SignInWindow } from "./SignInWindow";

/**
 * In place of a page of a workspace when nobody is signed in: the session ended, or the link came
 * from somebody else. The API answers "unknown" to both, so that a link says nothing about what
 * exists (ADR-0028); this screen says what a person can do about it.
 */
export function SignedOutScreen({ other }: { other: string | undefined }) {
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  return (
    <section
      role="alert"
      aria-labelledby="signed-out"
      className="max-w-2xl rounded-card border border-line bg-surface p-6 shadow-card"
    >
      <h2 id="signed-out" className="flex items-center gap-2 font-display text-lg font-semibold">
        <LogIn aria-hidden className="size-5 text-accent" />
        Sign in to open this data set
      </h2>
      <p className="mt-2 text-ink-muted">
        You are not signed in: your session may have ended. This page belongs to an uploaded data
        set, and only the person who uploaded it can open it.
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button
          ref={button}
          variant="default"
          onClick={() => {
            setOpen(true);
          }}
        >
          Sign in
        </Button>
        {/* The path stays, the scope goes: its filters name things of the other data set. */}
        <Link to={{ pathname }} className={buttonVariants({ variant: "outline" })}>
          Open {other ?? "the built-in data set"}
        </Link>
      </div>
      {open && (
        <SignInWindow
          reason="Sign in with the account that the workspace was uploaded from."
          onClose={() => {
            setOpen(false);
          }}
          onCloseAutoFocus={(event) => {
            returnFocus(event, button.current);
          }}
        />
      )}
    </section>
  );
}
