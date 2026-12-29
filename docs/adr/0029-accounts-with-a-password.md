# ADR-0029: Accounts with a password

- Status: accepted
- Date: 2026-12-29
- Relates to: ADR-0028
- Changes in ADR-0028: "Passwords" is no longer a rejected alternative; the limits of codes

## Context
ADR-0028 rejected passwords, because a code by e-mail does the same with less to protect. The human asked for the usual pair of "Create account" and "Sign in" with an address and a password, next to Google and Facebook. The code by e-mail stays as a third way.

## Decision
- **Hash.** Argon2id with 19 MiB, two passes and one lane, a salt of 16 bytes, stored as a PHC string. `cryptography` has it, and PyJWT needs that package already. At most four hashes run at once.
- **No key besides the salt.** Without `AUTH_SECRET` the server makes a new secret at each start, and a hash that depends on it would lose every password.
- **What a password may be.** 10 to 128 characters after all spaces became U+0020 and NFKC; not the own address, not fewer than four different characters, not one of a short list. No rules about digits or signs.
- **A registration is not a user.** Address, hash and name wait in `pending_registrations` until the code comes back. So nobody can prepare an account for somebody else's address and wait for the owner to come with Google. Whoever knows the password of a waiting registration gets 403 `email_not_verified`, everybody else 401. It stays for its day also when the owner sets a password, so that whoever began it does not learn of it.
- **A known address gets the same answer.** Only the mail differs: it says that the code replaces the password. The code proves the mailbox, as it does for a reset.
- **A code has a purpose** (`otp_login`, `register_verify`, `password_reset`), and each purpose has a cookie of its own. These cookies and the one of the providers now also have the prefix `__Host-` and the path `/`: a neighbour under the same domain could otherwise plant a registration of his own, whose code the owner then confirms. The pause of 60 s counts per purpose, so a reset can follow a registration; the five codes an hour count for all purposes together, so there are no more guesses than before.
- **A new password ends everything before it**, in one transaction: sessions and waiting codes. A waiting code then only looks open, for the same reason as the registration above. The password has a version; a sign-in of any kind that was proven before the change and begins its session after it is refused.
- **Wrong passwords.** 10 per address and 50 per network address (of IPv6 the /64) in 15 minutes, counted before the comparison. An unknown address costs the same work and gets the same answers. A browser in which the owner has signed in with the password holds a signed device token for 180 days and has ten attempts of its own until the password changes, so nobody can lock the owner out there. Attempts that work are limited too (200 per network address), and a person has at most 20 sessions.
- **"Forgot password" answers before the mail leaves**, for known and unknown addresses alike. Waiting for the mail service would tell who has an account. For the same reason a code whose mail did not leave stays open.
- **Linking** stays as in ADR-0028: Google joins an account only for an address it vouches for, Facebook never.

## Consequences
- Four tables and columns more: `password_credentials`, `pending_registrations`, `login_attempts`, `email_otp_codes.purpose`. Older files get them at the first start; sessions and waiting codes go on.
- Someone who knows an address can block its password with ten wrong ones, and its codes by asking for five. While that goes on, the owner gets in from a known browser or with Google only.
- Codes and sign-ins with a provider that are under way during the update have to be started again, because their cookies have new names.
- If the mail of a reset does not leave, only the log says so.
- There is no page to change a password while signed in; "Forgot password?" does it.

## Rejected alternatives
- Table `users` with a column for the hash: every query for a user would be near it.
- An unconfirmed row in `users`: each other way to sign in would have to know that it does not count.
- "This address is taken" at registration: tells who has an account.
- `argon2-cffi`: one more package for the same algorithm.
