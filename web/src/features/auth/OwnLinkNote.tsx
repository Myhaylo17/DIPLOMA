import { useRef, useState } from "react";
import { useUser } from "@/api/auth";
import { Button } from "@/components/ui/button";
import { returnFocus } from "./focus";
import { SignInWindow } from "./SignInWindow";

/** Under the refusal of a link to a workspace: a guest may be its owner. */
export function OwnLinkNote() {
  const user = useUser();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  if (user !== null) return null;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-2">
      <p>A workspace opens only for the person who uploaded it. If it is yours, sign in.</p>
      <Button
        ref={button}
        variant="default"
        onClick={() => {
          setOpen(true);
        }}
      >
        Sign in
      </Button>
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
    </div>
  );
}
