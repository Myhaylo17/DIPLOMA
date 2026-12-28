/** The foot of the sidebar: Sign in for a guest, the account and Sign out for everybody else. */
import { ChevronsUpDown, LogIn, LogOut } from "lucide-react";
import { DropdownMenu } from "radix-ui";
import { useEffect, useRef, useState } from "react";
import { useSignOut, useUser } from "@/api/auth";
import type { User } from "@/api/types";
import { cn } from "@/lib/utils";
import { ACCOUNT_ID, focusAccount, returnFocus } from "./focus";
import { SignInWindow } from "./SignInWindow";

const ROW =
  "flex h-10 w-full items-center gap-2 rounded text-sm text-nav-text hover:bg-nav-raised hover:text-white focus-visible:outline-nav-active max-xl:justify-center max-xl:px-0";

/** The picture belongs to another site: it may be missing, and it learns nothing about this one. */
function Avatar({ url, name }: { url: string | null; name: string }) {
  const [broken, setBroken] = useState(false);
  return (
    <span
      aria-hidden
      className="flex size-7 shrink-0 items-center justify-center overflow-hidden rounded-full border border-nav-muted/50 bg-nav-raised text-xs font-medium text-white uppercase"
    >
      {url && !broken ? (
        <img
          src={url}
          alt=""
          referrerPolicy="no-referrer"
          className="size-full object-cover"
          onError={() => {
            setBroken(true);
          }}
        />
      ) : (
        String.fromCodePoint(name.codePointAt(0) ?? 0x3f)
      )}
    </span>
  );
}

function AccountMenu({
  user,
  pending,
  onSignOut,
}: {
  user: User;
  pending: boolean;
  onSignOut: () => void;
}) {
  const name = user.email ?? user.display_name ?? "Your account";
  return (
    // Not modal: it is one small choice, and the page stays there for everybody meanwhile.
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger
        id={ACCOUNT_ID}
        title={name}
        className={cn(ROW, "px-1.5 data-[state=open]:bg-nav-raised")}
      >
        <Avatar key={user.avatar_url} url={user.avatar_url} name={user.display_name ?? name} />
        <span className="sr-only">Account: </span>
        <span className="min-w-0 flex-1 truncate text-left max-xl:sr-only">{name}</span>
        <ChevronsUpDown aria-hidden className="size-3.5 shrink-0 text-nav-muted max-xl:hidden" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          side="top"
          align="start"
          sideOffset={6}
          collisionPadding={8}
          className="z-50 max-w-[min(20rem,calc(100vw-1rem))] min-w-52 rounded-md border border-line bg-surface p-1 shadow-lg outline-none"
        >
          <DropdownMenu.Label className="border-b border-line px-2 pt-1 pb-2 text-xs wrap-anywhere text-ink-muted">
            Signed in as
            {user.display_name && (
              <span className="block text-sm font-medium text-ink">{user.display_name}</span>
            )}
            {(user.email ?? !user.display_name) && (
              <span className="block text-sm text-ink">{name}</span>
            )}
          </DropdownMenu.Label>
          <DropdownMenu.Item
            disabled={pending}
            onSelect={onSignOut}
            className="mt-1 flex h-9 cursor-pointer items-center gap-2 rounded px-2 text-sm outline-none select-none data-[highlighted]:bg-accent-tint"
          >
            <LogOut aria-hidden className="size-4 text-ink-muted" />
            Sign out
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

interface AccountPanelProps {
  /** Code of a sign-in with a provider that has just not worked. */
  failure: string | null;
  /** Takes everything of this person off the screen. */
  onSignOut: () => Promise<void>;
}

export function AccountPanel({ failure, onSignOut }: AccountPanelProps) {
  const user = useUser();
  const signOut = useSignOut(onSignOut);
  const [open, setOpen] = useState(failure !== null);
  const [shown, setShown] = useState(failure);
  const button = useRef<HTMLButtonElement>(null);
  // Signed in, here or in another tab: the window has done its work and must not come back.
  if (user && open) {
    setOpen(false);
    setShown(null);
  }

  // The menu that had the focus is gone together with the account.
  const leaving = useRef(false);
  useEffect(() => {
    if (user !== null || !leaving.current) return;
    leaving.current = false;
    focusAccount();
  }, [user]);

  return (
    <div className="sticky bottom-0 min-h-15 shrink-0 border-t border-nav-raised bg-nav px-2.5 py-2 max-xl:px-2">
      {user && (
        <AccountMenu
          user={user}
          pending={signOut.isPending}
          onSignOut={() => {
            leaving.current = true;
            signOut.mutate(undefined, {
              onError: () => {
                leaving.current = false;
              },
            });
          }}
        />
      )}
      {user === null && (
        <button
          ref={button}
          id={ACCOUNT_ID}
          type="button"
          title="Sign in"
          className={cn(ROW, "gap-3 px-2")}
          onClick={() => {
            setOpen(true);
          }}
        >
          <LogIn aria-hidden className="size-4.5 shrink-0" />
          <span className="max-xl:sr-only">Sign in</span>
        </button>
      )}
      {user && signOut.error && (
        <p role="alert" className="px-1.5 pt-1 text-xs wrap-anywhere max-xl:sr-only">
          You are still signed in. {signOut.error.message}
        </p>
      )}
      {user === null && open && (
        <SignInWindow
          reason="With an account you can upload your own data sets. The built-in data needs none."
          failure={shown}
          onClose={() => {
            setOpen(false);
            setShown(null);
          }}
          onCloseAutoFocus={(event) => {
            returnFocus(event, button.current);
          }}
        />
      )}
    </div>
  );
}
