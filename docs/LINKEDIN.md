# LinkedIn channel

Quickly can run LinkedIn outreach next to email: connect LinkedIn accounts, upload
lists of LinkedIn profiles, and run campaigns that send connection requests and
follow-up messages on a daily, randomized schedule.

> **Risk:** automating a LinkedIn account breaks LinkedIn's User Agreement. Accounts
> can be restricted or banned. Quickly keeps volumes low by default and stops an
> account as soon as LinkedIn shows a checkpoint or restriction, but the risk is yours.

## How it works

- **LinkedIn worker** (`linkedin-worker` container, `Dockerfile.linkedin-worker`) owns
  every browser. The API never opens LinkedIn itself. At most `LINKEDIN_MAX_BROWSERS`
  (default 3) accounts have a browser open at the same moment.
- **One identity per account.** Each account has its own residential proxy, a
  persistent browser profile under `/data/linkedin/profiles/<id>`, and a fixed user
  agent, screen size, language and timezone matched to the proxy's country.
- **Live login.** You sign in through a live view of the account's own browser in the
  dashboard (LinkedIn → account → Sign in). You type the password and pass any 2FA
  yourself. Quickly saves only the session cookies, encrypted with
  `QUICKLY_ENCRYPTION_KEY`. Passwords are never stored.

## Setup

1. Start the stack as usual. Both compose files build the worker:
   ```bash
   docker compose -f docker-compose.dev.yml up -d --build   # development
   docker compose up -d --build                             # production with Caddy
   ```
   The worker downloads Google Chrome (Chromium on arm64) at build time, so the first
   build takes a few minutes.
2. Caddy routes `/api/linkedin/live-login` to the worker. If you run your own reverse
   proxy instead, route that path (a WebSocket) to `linkedin-worker:8100` and the rest
   to the app as before.
3. Open **LinkedIn → Add account**, enter a name and the account's residential proxy.
   Quickly tests the proxy and shows its exit IP and country.
4. Click **Sign in to LinkedIn** and sign in through the live view.

In production the worker image is `allroundexperts/quickly-linkedin-worker`, published
with the same version tags as `allroundexperts/quickly`. Run it next to the app with
the same `.env` and database, as in `docker-compose.yml`, and keep
`/data/linkedin` on a volume.

## Proxies

- Use one sticky residential (or ISP) IP per account, in the country the account
  normally logs in from. Never share a proxy between accounts.
- HTTP and HTTPS proxies with a username and password work. Chrome can't use a SOCKS5
  proxy that needs a username and password; use your provider's HTTP endpoint.

## Lead lists

Upload a CSV under **LinkedIn → Lead lists**. It needs a column of LinkedIn profile
URLs (`LinkedIn URL`, `Profile URL`, or any column whose values are profile URLs).
`First Name`, `Last Name`, `Company` and `Title` are picked up; every other column is
kept as a custom field for message templates. URLs are normalized, so the same person
in two lists or two URL formats is stored once.

## Campaigns

A campaign is a connection request (with an optional note of up to 300 characters)
followed by up to nine messages. The first message goes a set number of days after
the person accepts; each later one a set number of days after the previous message.
Templates take `{{first_name}}`, `{{last_name}}`, `{{company}}`, `{{title}}` and any
CSV column, like `{{industry}}`.

Choose one or more sending accounts and add lead lists, then start the campaign. Each
lead stays with the account that sent its request. A person already being contacted
by another campaign is skipped. The sequence stops for a lead as soon as they reply.

## The engine

The worker runs a planner every minute. For each active, signed-in account it:

- works only inside the account's working hours, in the account's timezone, with the
  start shifted 0 to 60 minutes each day, and takes one random rest day per week;
- starts accounts at random times, so they never all start together, and never opens
  more than `LINKEDIN_MAX_BROWSERS` browsers at once;
- spreads the day's budget over several short sessions. A session browses the feed,
  checks for accepted requests every 2 to 4 hours, sends due messages, then sends 3 to
  6 connection requests, with 45 to 150 seconds (sometimes 4 to 10 minutes) between
  actions, curved mouse movement and uneven typing;
- keeps daily volume within the account's caps with ±20% daily variation, and ramps
  new accounts up from 5 requests a day by 2 a day while warm-up is on;
- pauses the account if fewer than 20% of its last 25 requests (older than a week) were
  accepted, and stops it if LinkedIn signs it out, shows a checkpoint, or says the
  weekly invitation limit is reached (requests resume a day later).

Every action is logged under the campaign's **Recent activity**. When a LinkedIn page
doesn't look as expected, the worker saves a screenshot under
`/data/linkedin/debug/` and records the error on the lead. All LinkedIn selectors live
in `app/linkedin/worker/linkedin_ui.py`.

## Environment variables

| Variable | Where | Default | Purpose |
| --- | --- | --- | --- |
| `LINKEDIN_WORKER_URL` | app | `http://linkedin-worker:8100` | Where the API reaches the worker |
| `LINKEDIN_MAX_BROWSERS` | worker | `3` | Browsers open at the same time, across all accounts |
| `LINKEDIN_DATA_DIR` | worker | `/data/linkedin` | Browser profiles (keep on a volume) |
| `LINKEDIN_BROWSER_CHANNEL` | worker | `chrome` | `chrome` or `chromium` |
| `LINKEDIN_BROWSER_PATH` | worker | unset | Use a specific browser binary instead |
| `LINKEDIN_HEADLESS` | worker | `1` | Set `0` to watch the browser when debugging locally |
| `LINKEDIN_ENGINE` | worker | `1` | Set `0` to stop all automatic sending |

`LINKEDIN_PROXY_CHECK_URL`, `LINKEDIN_LOGIN_URL`, `LINKEDIN_TEST_BASE_URL` and
`LINKEDIN_TIME_SCALE` exist only to point the worker at fake pages and shorten waits
in local tests.

## Running locally without Docker

```bash
pip install -r requirements.txt -r requirements-linkedin.txt
python -m playwright install chrome
uvicorn app.main:app --port 8000 &
LINKEDIN_WORKER_URL=http://localhost:8100 \
uvicorn app.linkedin.worker.app:app --port 8100 &
cd frontend && VITE_LINKEDIN_WORKER_URL=http://localhost:8100 npm run dev
```
Set `LINKEDIN_WORKER_URL` for the app process and `LINKEDIN_DATA_DIR` to a writable
folder for the worker.
