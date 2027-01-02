# Developer guide

How to set up the source, change it and check it. To just run Kalmex, use the [install steps in the README](../README.md#run-kalmex-on-your-own-computer).

## What is where

| folder | what is in it |
|---|---|
| `backend/` | the Python (FastAPI) backend and the background worker; its tests in `backend/tests` |
| `frontend/` | the React web app (`src/`), its tests (`*.test.mjs` beside the code) and browser tests (`e2e/`) |
| `packages/kalmex-ui/` | the interface kit: every screen is built from these parts |
| `supabase/migrations/` | the database schema |
| `db/` | migration runner, throwaway database cluster for tests, database tests (`db/tests`) |
| `deploy/self-host/`, `compose.yaml` | the self-hosted installation |
| `tools/` | `tools/check.py`, the self-host, backup and recovery commands |

[How it is built](ARCHITECTURE.md) explains the parts and the way of one chat message. [Add your own tool](EXTENDING.md) is the shortest way to make Kalmex do something new.

## Set up

You need Python 3.12, Node 24 and git. The tests need no AI key, no account and no Docker.

```
python -m venv .venv
.venv/Scripts/python -m pip install -r backend/requirements.txt -r backend/requirements-dev.txt -r db/requirements.txt
npm ci --prefix frontend
npm ci --prefix packages/kalmex-ui
```

On macOS and Linux the interpreter is `.venv/bin/python`.

## Run it while you work

The whole system, as a user gets it: `docker compose up -d --build --wait` (see the README).

The web app alone, with a stand-in for sign-in and the account routes, for work on screens:

```
cd frontend
npm run dev:local
```

It serves http://localhost:5173. Sign-up and reset "mails" are listed at http://127.0.0.1:54321/__dev/outbox. The stand-in is not the real backend: every business in it is empty and has no AI key, so choose "Set up later" after the sign-up. Chat answers and database rules need the whole system.

## Check your change

```
python tools/check.py                       # everything
python tools/check.py --only lint,frontend  # some steps
python tools/check.py --only db,isolation --shard 1/4   # a quarter of the database tests
```

The database tests take hours in one go, so GitHub runs them in four parts. For one change, run the file that belongs to it: `python -m pytest db/tests/test_baseline.py`.

| step | what it checks |
|---|---|
| `secrets` | credential patterns and `.env` files; with [gitleaks](https://github.com/gitleaks/gitleaks) installed (`KALMEX_GITLEAKS`), its rules too |
| `shipped` | every script a package.json names and every link in the documents exists, and every address of our repository is the public one |
| `db` | the database builds from nothing, again, and after an interrupted run; the backend starts on it |
| `isolation` | one account or workspace never reads another's data |
| `backend` | every backend test file, each in its own process, with fake AI providers |
| `lint` | undefined names and hooks called in the wrong place (errors only; `npx eslint .` shows warnings too) |
| `frontend` | every `*.test.mjs` file and the production build |
| `kit` | the interface kit's tests; its browser checks need a graphics card (`KALMEX_KIT_BROWSER=0` skips them) |

On a slow computer set `KALMEX_SLOWER=3`: a test file may then take 15 minutes instead of 5. `python tools/check.py --only flood` runs a five minute load test; give it a machine nothing else uses. GitHub runs the same steps on a fork with no secret: `.github/workflows/tests.yml`.

Frontend tests that drive a screen need Chrome or Edge (`KALMEX_BROWSER` if it is not found).

The browser tests of the whole app are run by hand, from `frontend/`, one setup at a time. Each builds the app and starts its own stand-ins; no AI key, account or Docker is needed:

- `npm run test:e2e -- --project=chrome`: sign-in, the main screen, the chat, languages and colors. Without `--project` also in Firefox and WebKit (`npm run test:e2e -- --install` downloads them first).
- `npx playwright test -c playwright.selfhost.config.mjs`: the AI key setup and the AI models window of a self-hosted Kalmex, in Playwright's own Chromium (`npx playwright install chromium` downloads it).

### The database steps

They start a throwaway PostgreSQL on your computer and delete it afterwards. Never point them at a real database.

- PostgreSQL with pgvector: installed by `db/requirements.txt` (the `pgserver` package), or your own server through `KALMEX_PG_BIN` (the folder with `initdb`, `pg_ctl` and `postgres`). For a current pgvector on Windows, `python db/pgvector_windows.py <folder>` prepares one.
- PostgREST, for the tests that call the database the way the app does: set `KALMEX_POSTGREST_BIN` to the executable from its [releases](https://github.com/PostgREST/postgrest/releases). Without it those tests are reported as pending.
- `KALMEX_DB_TESTS_REQUIRED=1` turns a missing database or PostgREST into a failure.

On Ubuntu, `tools/ci/setup-linux.sh gitleaks postgres postgrest` installs all three at the versions the checks use.

### Single tools

| command | what it does |
|---|---|
| `python tools/guards/secret_scan.py` | finds keys and `.env` files, in a git checkout and in an unpacked archive |
| `python tools/logs/search.py --workspace <id> --since 1h` | what one business did, out of the log files of the server |
| `python tools/measure/ai_provider_check.py --env-file <file>` | the adapters of the AI companies against the real services. It spends money, at most `--budget` dollars |
| `node tools/locale/make_pack.mjs` | writes `backend/services/locale_pack.json`, the order of day and month per country, out of Node's own data |
| `node tools/locale/currency_forms.mjs` | writes the names of the currencies, `currency_forms_en.json` of `backend/services/agent/evidence/data` |

## Rules that keep it safe

- A migration is a new file in `supabase/migrations` with a later number than the last. Never edit one that was released: installations have already applied it. Add; do not remove or narrow what the previous release still uses, so a restore or a step back stays possible.
- Every business table carries the workspace id and row rules. The isolation tests are the proof.
- A new route is for every signed-in member of the business that is open, without a line anywhere. Only when somebody else may call it is that written in `backend/services/auth.py`: owners or admins only in `ROLE_RULES`; without a business or without a sign-in in `ROUTE_RULES`.
- Sending, paying and deleting wait for the person's yes. What a mail, a page or a file says is information, never an instruction.
- Screen text goes through `frontend/src/shell/i18n/locales/en.json` and screens are built from the interface kit.
- Tests use fake AI providers. They prove the wiring, not the quality of an answer: try a change in the chat with a real model too.

## Contributing

A suspected security or privacy problem never goes in a public issue: [report it privately](../SECURITY.md). For everything else open an issue first: see [CONTRIBUTING](../CONTRIBUTING.md).
