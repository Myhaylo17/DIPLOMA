# KPI Tree & What-If Simulator

A local web application that explains why a KPI changed and what might happen if you change a lever. Bachelor's thesis project on a car-rental business.

- **Why did revenue or profit change?** An LMDI decomposition splits the change into volume, mix, price and cost effects, with no unexplained rest.
- **What did the numbers look like at the time?** Tariffs, cost rules and the fleet are versioned (SCD2), so past months use the values that were valid then.
- **What if we change the price or the fleet?** A Monte Carlo simulation on estimated price elasticities gives a range, not one number.
- **Can the data be trusted?** Quality rules send broken rows to quarantine before they reach a KPI, and every number on screen can be explained down to its SQL.

**Your own data.** "Upload dataset" in the sidebar takes a CSV (also `.csv.gz`), Parquet or flat JSON file of up to 2 GB and 15 million rows, asks which column is what, and builds an isolated workspace that every page can show. It is yours alone: uploading asks you to sign in, everything else works without an account. The base data set never changes ([ADR-0026](docs/adr/0026-ui-ingest-and-workspaces.md), [ADR-0027](docs/adr/0027-ingest-at-15-million-rows.md), [ADR-0028](docs/adr/0028-accounts-and-private-workspaces.md)). A host sets its own limits with `INGEST_MAX_MB`, `INGEST_MAX_ROWS` and the other variables of [`.env.example`](.env.example).

The core knows nothing about cars: the domain lives in `profiles/*.yaml` and `metrics/registry.yaml`. A second profile on real hotel bookings runs on the same code.

> **The car-rental data are synthetic.** They are generated with planted events, so the right answer is known. No parameter was fitted to real data yet. See [what is modelled and what is real](docs/modelled_vs_real.md).

![KPI tree and decomposition](docs/screens/2-kpi-tree.png)

More screenshots: [`docs/screens/`](docs/screens/).

## Start

Needed: [uv](https://docs.astral.sh/uv/), Node 22.12 or newer, pnpm 12, GNU Make and Git. On Windows run `make` from Git Bash. Python 3.12 is installed by `uv`.

```bash
make setup            # dependencies
make data TIER=S      # generate the raw data and the ground truth (seed 42)
make etl TIER=S       # raw -> bronze -> silver -> gold, then verify against the ground truth
make run              # API on http://localhost:8000, web on http://localhost:5173
```

Settings and their defaults are in `.env.example`. `docker compose up` does not work yet (Phase 9).

**Signing in.** On your own machine nothing has to be set up: create an account with any address and read the code that confirms it in the terminal of the API. Real mail and the buttons of Google and Facebook need a `.env`, see [Auth setup](#auth-setup). For a public address set `PUBLIC_URL` (https), `AUTH_SECRET`, and a way to send mail:

| Way to sign in | Variables |
|---|---|
| Password or code by e-mail, own mail server | `EMAIL_PROVIDER=smtp`, `EMAIL_FROM`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_SECURITY` |
| Password or code by e-mail, Resend | `EMAIL_PROVIDER=resend`, `EMAIL_FROM`, `RESEND_API_KEY` |
| Google | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`; redirect address `<PUBLIC_URL>/api/v1/auth/oauth/google/callback` |
| Facebook | `FACEBOOK_CLIENT_ID`, `FACEBOOK_CLIENT_SECRET`; redirect address `<PUBLIC_URL>/api/v1/auth/oauth/facebook/callback` |

A button appears once both of its values are set. Behind a proxy also set `FORWARDED_ALLOW_IPS` to its address, or all visitors share one limit for codes.

### Auth setup

Copy `.env.example` to `.env` in the root of the repository and fill in only what you need. The file is git-ignored. The API reads it at every start, so restart `make run` after a change. A variable that is already set in the shell wins.

**1. Mail**, one of the two:

*Gmail.* Turn on 2-Step Verification, create an App Password at <https://myaccount.google.com/apppasswords>, and put its 16 letters here. The password of the account does not work.

```ini
EMAIL_PROVIDER=smtp
EMAIL_FROM=you@gmail.com
SMTP_HOST=smtp.gmail.com
SMTP_USER=you@gmail.com
SMTP_PASSWORD=abcdefghijklmnop
```

The port is 587 with STARTTLS if nothing else is set; `SMTP_PORT=465` switches to SSL by itself. Any other mail server that takes a password works the same way. Personal Outlook.com mailboxes refuse passwords over SMTP.

*Resend*, the shortest way: create a key at <https://resend.com/api-keys>. Without a domain of your own, mail comes from `onboarding@resend.dev` and reaches only the address of your Resend account.

```ini
EMAIL_PROVIDER=resend
EMAIL_FROM=onboarding@resend.dev
RESEND_API_KEY=re_...
```

**2. Google.** In the [Google Cloud Console](https://console.cloud.google.com/auth/clients) set up the consent screen, add yourself as a test user while the app is in testing, and create an OAuth client of the type "Web application" with this Authorized redirect URI:

```text
http://localhost:5173/api/v1/auth/oauth/google/callback
```

```ini
GOOGLE_CLIENT_ID=....apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=...
```

**3. Facebook.** At [Meta for Developers](https://developers.facebook.com/apps) create an app with the use case for Facebook Login and allow `email` and `public_profile`. The App ID and the App secret are under App settings, Basic. The Valid OAuth Redirect URI is:

```text
http://localhost:5173/api/v1/auth/oauth/facebook/callback
```

While the app is in development mode, Meta may refuse to save a `localhost` address because it allows those by itself; then leave the field empty. Only people with a role in the app can sign in until it is published.

```ini
FACEBOOK_CLIENT_ID=1234567890
FACEBOOK_CLIENT_SECRET=...
```

**4. Check it.** This names a wrong value, prints the redirect addresses to register, and shows what the mail server answered. It prints no secret.

```bash
uv run python scripts/check_auth_config.py --send-test-email you@gmail.com
```

The API says the same in one line when it starts: `Auth config: email=smtp (configured) | oauth=google,facebook | public_url=...`.

**Another port.** The addresses above are those of the web server, not of the API on 8000. If you open the application on another port, such as 5174, set `PUBLIC_URL=http://localhost:5174` and register the redirect addresses with that port.

**Second profile (real data).** Download the hotel booking file named in [`e6_hotel_bookings.md`](experiments/results/e6_hotel_bookings.md) (CSV, not part of this repository), then `make e6 HOTEL_CSV=path/to/hotels.csv` and choose it under "Dataset" in the sidebar.

## How it works

```mermaid
flowchart LR
  gen[Generator<br/>raw + ground truth] --> bronze[Bronze<br/>append only]
  csv[Real CSV or<br/>uploaded file] --> bronze
  bronze --> dq{DQ gate<br/>rules R01-R10}
  dq -- rejected --> quarantine[Quarantine]
  dq --> silver[Silver<br/>SCD2, proration]
  silver --> gold[(Gold<br/>analytic.duckdb)]
  gold --> metrics[Metrics layer<br/>YAML registry, SQL]
  metrics --> engine[Engine<br/>LMDI, What-If]
  metrics --> api[FastAPI]
  api --> web[React web app]
  api <--> state[(app_state.sqlite<br/>scenarios, workspaces,<br/>accounts)]
```

| Folder | What is in it |
|---|---|
| `src/kpitree/generator` | Synthetic data with known events, elasticities and defects |
| `src/kpitree/contracts` | Table schemas; the data dictionary is generated from them |
| `src/kpitree/etl`, `quality` | Medallion pipeline, SCD2, quality rules |
| `src/kpitree/engine` | Pure math: LMDI, baselines, elasticity, Monte Carlo |
| `src/kpitree/metrics`, `api` | Metric registry, SQL generator, REST API |
| `web/` | React and TypeScript |
| `experiments/` | E1 to E6 and their stored results |

The engine and the contracts do no input or output; `import-linter` checks the layers.

## Results

One machine, one or a few seeds. Each row links to the stored run, which names its command and commit.

| | Question | Result | Target | Data |
|---|---|---|---|---|
| E1 | Are planted events and defects recovered? | Defects: recall and precision 1.0000. Events: the sign is right for all 6, the error is within 2 % of the change of the metric for 2 of 6 on [S](experiments/results/e1_events_S-42-92bad0d5.md) and 1 of 6 on [M](experiments/results/e1_events_M-42-f1f021f5.md), and within 2 % of the planted effect for 1 of 6 and 2 of 6 | Defects met, **events missed** | Synthetic |
| E2 | What do today's versions do to the past? | On [S](experiments/results/e2_pit_S-42-92bad0d5.md), 36 months: revenue at tariff +6.80 %, profit -48.73 % | None set | Synthetic |
| E3 | Does LMDI leave a residual? | [10,000 random scenarios](experiments/results/e3_methods.md): largest relative residual 1.51e-15; Laspeyres and Paasche have a median of about 3 % | 1e-9, met | Random |
| E4 | How good is the What-If forecast? | [Six data sets](experiments/results/e4_summary.md), 12 held-out months: WAPE 2.8 to 4.9 % for revenue, 65 to 94 % for profit. Repeating last year without a model gives 3.8 to 5.3 % and 90 to 121 % | 15 %: revenue met, **profit missed** | Synthetic |
| E5 | Does it scale? | [61.6M raw bookings](experiments/results/e5_table.md): ETL in 30 min with 4.6 GiB RAM and up to 31.4 GiB of temporary files on disk. What-If p95 272 ms, decomposition 87 ms | Works on L; **3 of the 8 endpoints with a target miss it there**, none on S and M | Synthetic |
| E6 | Does the core run on another domain? | [119,390 hotel bookings](experiments/results/e6_hotel_bookings.md): largest relative residual 6.7e-16, 717 rows quarantined | Residual 0, met | Real |

Why targets are missed: [known limitations](docs/known_limitations.md#behaviours-to-know-phase-8-experiments).

![Error of the recovered effects](experiments/results/figures/e1_planted_events.png)

All figures: [`experiments/results/figures/`](experiments/results/figures/).

### Repeat the experiments

```bash
make experiments TIER=S          # E1 to E4 and the What-If check on the published run only
make experiment-data             # five more data sets: M-42 and S-1 to S-4
make experiments-all             # as in the table: E4 on all six, E1 to E3 on S-42 and M-42; then the figures
make e5 TIER=S REPEATS=5         # E5 for one tier, in its own folder data/bench; also M and L
make e5-table                    # E5: the tiers side by side
make e6 HOTEL_CSV=path/to.csv    # E6 on the real file
make figures                     # draw the figures from the stored results
```

`make experiments-all` needs the published run `S-42` (see Start). Every run of E1 to E6 keeps a dated copy in `experiments/results/history/`. A repeated run gives the same numbers; only times and memory differ.

## Development

```bash
make check-fast   # lint, types, layers, fast tests
make check        # everything, web included
pnpm --dir web exec playwright install chromium   # once, before the first make e2e
make e2e          # browser tests with accessibility checks
make load         # upload tests with up to 5 million rows; load-heavy: 15 million
```

## Documentation

- [Modelled and real data, sources, licences](docs/modelled_vs_real.md)
- [Known limitations](docs/known_limitations.md) and [assumptions](docs/assumptions.md)
- [Data dictionary](docs/data_dictionary.md), generated from the contracts
- [Decisions (ADR)](docs/adr/), [progress and evidence per phase](docs/PROGRESS.md)
- [Knowledge base](docs/KNOWLEDGE_BASE.md) (Ukrainian): scope, math, pages, experiments

## Data attribution

E6 uses "Hotel booking demand datasets" by N. Antonio, A. de Almeida and L. Nunes (Data in Brief, 2019), read from the TidyTuesday copy. Licences: [modelled and real data](docs/modelled_vs_real.md#sources-and-licences).
