# ADR-0028: Accounts and private workspaces

- Status: accepted
- Date: 2026-12-28
- Relates to: ADR-0003, ADR-0008, ADR-0026, ADR-0027
- Changed by: ADR-0029 (passwords, limits of codes)
- Changes in ADR-0026: uploads have an owner; "There is no login" no longer holds

## Context
Until now everybody who could open the application saw and could delete every upload. The human asked for personal accounts with an e-mail code, Google and Facebook, and for workspaces that only their owner sees. The built-in data must stay open to everybody without an account.

## Decision
- **Guest Mode.** Nothing on a built-in data set asks who the visitor is. Only `POST /ingest/upload`, `POST /ingest/run`, `GET /ingest/jobs/{id}` and `DELETE /workspaces/{id}` answer a guest with 401.
- **One place decides.** Every route, explain key and saved scenario gets its data through `profile_catalog(state, profile, visitor)`. A workspace of somebody else is 404 `unknown_profile`, word for word the answer for an id that never existed; 403 would say that it exists. Uploads and jobs behave the same. Names are unique per owner, so a refused name says nothing about others.
- **A package of its own.** `kpitree.auth` imports only `common` and knows no web framework; `api/visitor.py` turns it into cookies and dependencies. Its settings are a class of their own, and the child process that reads an uploaded file gets none of its variables.
- **E-mail code.** Six random digits, valid for 10 minutes and five attempts; only an HMAC with `AUTH_SECRET` is stored. One code per 60 s and five per hour, counted per e-mail address and per network address (of IPv6 the /64). A code works only in the browser that asked for it, which holds its random id in a cookie, so nobody else can use up its attempts. The answer does not tell whether an account exists.
- **Google and Facebook.** Authorization code flow with `state`, `nonce` and PKCE (S256). The three values travel in a signed `HttpOnly` cookie for ten minutes. The ID token of Google is checked against its published keys. For Facebook the code is exchanged with the client secret and the profile is read with `appsecret_proof`.
- **Linking accounts.** A provider signs a person in to an existing account only if it vouches for the address: Google for `gmail.com` and Workspace domains. Facebook does not document that an address is verified, so it never joins an existing account; that person gets a separate one.
- **Sessions.** A signed access token (15 minutes) and a random refresh token (30 days, stored as a hash) that changes at each renewal. It names its session, so any replaced token that comes back ends the session for everybody. There are two exceptions: requests sent together (60 s), and an answer with the new token that never reached the browser (one day). The session is looked up at each request, so signing out counts at once. Cookies are `HttpOnly; Secure; SameSite=Lax`, the two of the session with the prefix `__Host-`; unsafe requests from another origin get 403.
- **Limits.** Workspaces, open uploads and waiting jobs are limited per person and for the server, and an upload that stops arriving ends. A guest can store only scenarios on built-in data, at most 50 per data set.
- **Older files.** `owner_id` is added to existing tables at the first start. Workspaces from before have no owner: they stay on the disk and nobody is shown them.

## Consequences
- New runtime dependencies: PyJWT with `cryptography`, httpx, email-validator.
- Every request with our cookies costs one or two reads of SQLite. A guest costs none.
- A person who signs in with Facebook and later with a code for the same address has two accounts with separate data sets.
- Someone who knows an e-mail address can ask for codes and use up its limit for an hour. A provider button still works for that person then.
- Tests use stand-ins for the providers and for the mail service. No real sign-in with Google or Facebook and no real delivery has been tried: that needs credentials.

## Rejected alternatives
- A hosted identity service or an auth framework: another service to run and to pay, or a second way to store users next to `app_state.sqlite`.
- Passwords: more to protect (storage, reset, leaked passwords) for no gain over a code.
- Tokens in `localStorage`: any injected script could read them.
- Access tokens without a look-up: signing out would only count after up to 15 minutes.
