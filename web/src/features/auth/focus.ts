/** The control of the account at the foot of the sidebar: it is on every page, for everybody. */
export const ACCOUNT_ID = "account";

export const focusAccount = () => {
  document.getElementById(ACCOUNT_ID)?.focus({ preventScroll: true });
};

/**
 * Where the focus goes when the sign-in window closes: back to its opener, or to the account if the
 * opener has gone because somebody is signed in. A window that replaced this one keeps it.
 */
export function returnFocus(event: Event, opener: HTMLElement | null): void {
  event.preventDefault();
  if (document.querySelector("[role=dialog],[role=alertdialog]")) return;
  if (opener) opener.focus({ preventScroll: true });
  else focusAccount();
}
