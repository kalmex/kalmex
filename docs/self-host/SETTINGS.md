# Server settings

Generated with `python tools/self_host/settings.py`.
In a Docker installation the program web is the service `backend` and background is the service `worker`. The installer supplies the required values.

A setting that `compose.yaml` takes from outside (it stands there as `${NAME`) goes into the `.env` file beside it. Any other name of this list is not passed on from `.env`: write it with its value under `environment` of the services that need it in a file named `compose.override.yaml` in the same folder. Then run `docker compose up -d`. For example:

```yaml
services:
  backend:
    environment:
      KALMEX_MONTHLY_AI_BUDGET_USD: "50"
  worker:
    environment:
      KALMEX_MONTHLY_AI_BUDGET_USD: "50"
```

Optional overrides use the product default when absent. An optional feature without a default stays off.

| Name | Program | Need | Affected feature | Setup |
|---|---|---|---|---|
| SUPABASE_URL | web, background | Required | Database access | Use the project API URL. |
| SUPABASE_SERVICE_ROLE_KEY | web, background | Required | Server operations | Use the project service key. |
| SUPABASE_ANON_KEY or SUPABASE_PUBLISHABLE_KEY | web, background | Required | Signed-in database access | Use the public project key. |
| KALMEX_VAULT_KEYS or KALMEX_VAULT_KEY | web, background | Required | Encrypted connections | Install the vault key ring. |
| ALLOWED_ORIGIN | web | Required | Browser access | Use the exact address of the web app. |
| KALMEX_OPERATOR_ID | web | Required | Operator audit | Name the operator of the server. |
| KALMEX_APP_URL | web, background | Optional | Account links | Use the web app address. |
| KALMEX_BACKEND_URL | web, background | Optional | Account connection callbacks | Use the public API address. |
| GOOGLE_OAUTH_CLIENT_ID | web, background | Optional | Gmail and Calendar | Add the web client ID from Google Cloud. |
| GOOGLE_OAUTH_CLIENT_SECRET | web, background | Optional | Gmail and Calendar | Add the matching client secret. |
| KALMEX_MAIL_API_URL | web, background | Optional | Account notifications | Send over the web instead of SMTP, for hosts that block mail ports: the address of the mail service, for example https://api.resend.com/emails. Uses the sender address below. |
| KALMEX_MAIL_API_KEY | web, background | Optional | Account notifications | Add the key of that mail service. |
| KALMEX_SMTP_HOST | web, background | Optional | Account notifications | Add your mail server (also used by the sign-in service). |
| KALMEX_SMTP_PORT | web, background | Optional override | Account notifications | Add its port: 587 (STARTTLS) or 465 (TLS). |
| KALMEX_SMTP_USER | web, background | Optional override | Account notifications | Add the mail account name, if the server asks for one. |
| KALMEX_SMTP_PASSWORD | web, background | Optional override | Account notifications | Add the mail account password, if the server asks for one. |
| KALMEX_SMTP_FROM | web, background | Optional | Account notifications | Add the sender address. |
| KALMEX_SMTP_PLAIN_HOSTS | web, background | Optional override | Account notifications | Name your own mail catcher only if it has no TLS (exact host names, comma list). Never used with a login. |
| KALMEX_ALLOW_SIGNUP | self-hosted install | Optional | New accounts | Sign-up closes after the first account. Set true to open it for more people, remove it to close it again. |
| KALMEX_TRUSTED_PROXY | self-hosted install | Optional | Visitor addresses | Only when your own proxy stands in front: the network it reaches Kalmex from. See the README. |
| KALMEX_EMAIL_LOGO_URL | web, background | Optional override | Custom email logo | Use a public HTTPS PNG address. |
| KALMEX_BACKUP_MANIFEST | web | Optional | Backup verification | Mount the verified manifest and set its path. |
| KALMEX_VERSION | web | Optional | Update checks | Set the installed version. |
| KALMEX_LATEST_APP_VERSION_WEB | web | Optional | Update checks | Set the latest web version. |
| KALMEX_GEOIP_CSV | web, background | Optional | Country on sign-in notices | Mount a country database and set its path. |
| KALMEX_ERROR_DSN or SENTRY_DSN | web, background | Optional | External error reports | Set the error tracker address. |
| KALMEX_CUSTOM_TOOLS | web, background | Optional override | Your own tools | Set 0 to switch off the tools in backend/custom_tools (docs/EXTENDING.md), 1 to switch them on. Without it they are on for a self-hosted install and off on a hosted server. |
| KALMEX_CUSTOM_TOOLS_DIR | web, background | Optional override | Your own tools | Read the tools from another folder. |
| KALMEX_WORKER_CONCURRENCY | background | Optional override | Background jobs | How many jobs run at the same time. Default 4. |
| KALMEX_WORKER_PER_WORKSPACE | background | Optional override | Background jobs | How many of them may belong to one business. Default 2. |
| KALMEX_WORKER_POLL_SECONDS | background | Optional override | Background jobs | How often the worker looks for a new job. Default 2 seconds. |
| KALMEX_WORKER_LEASE_SECONDS | background | Optional override | Background jobs | A job whose worker gave no sign for three times as long is taken over by another worker. Default 60 seconds. |
| KALMEX_WORKER_HEARTBEAT_SECONDS | background | Optional override | System check | How often the worker reports that it runs. Default 90 seconds. Over 120 the System check takes it for stopped. |
| KALMEX_JOB_RETRY_SECONDS | background | Optional override | Background jobs | The pause before a failed job is tried again; it grows with each try. Default 30 seconds. |
| KALMEX_SIGN_IN_ALERTS | web, background | Optional override | Mail about a new sign-in | Set 0 to send none. Without it they are sent once a mail server is set. |
| KALMEX_SIGN_IN_CHECK_SECONDS | web, background | Optional override | Mail about a new sign-in | How often the worker looks for new sign-ins. Default 30 seconds. |
| KALMEX_SIGN_IN_SETTLE_SECONDS | web, background | Optional override | Mail about a new sign-in | How long a browser has to name itself before its sign-in counts as unknown. Default 120 seconds. |
| KALMEX_MIN_APP_VERSION_WEB | web | Optional override | Update checks | The oldest version of the web page that is still served: an older open page is asked to reload. Without it every version is. |
| KALMEX_WS_ACCESS_EVENTS_SECONDS | web | Optional override | Live page | How soon an open page notices that its person left the business or has another role. Default 1 second. |
| KALMEX_WORKER_INLINE | web | Optional override | For developers | Set 1 to run the background jobs inside the web program. An installation has a worker of its own. |
| SITE_ORIGINS | web | Optional override | Browser access | More web addresses whose pages may call the server, separated by commas. The Docker installation sets its own address. |
| KALMEX_TRUST_PROXY | web | Optional override | Visitor addresses | Set 1 when a proxy in front passes on the address of the visitor. The Docker installation sets it. |
| ADMIN_TOKEN | web | Optional override | Key rotation and server details | Opens `/admin/vault/rotate`, `/admin/vault/check` and the details of `/health`, sent in the header X-Admin-Token. There is no standard value: the installer makes a random one, and without one these addresses refuse everything. |
| KALMEX_RATE_LIMITS | web | Optional override | Requests per minute | Set 0 to switch the limits off. |
| KALMEX_RATE_BUSINESS_RPM | web | Optional override | Requests per minute | The limit of a whole business. Default 600. |
| KALMEX_RATE_PERSON_RPM | web | Optional override | Requests per minute | The limit of one person in a business. Default 300. |
| KALMEX_BACKUP_INTERVAL_HOURS | web | Optional override | Backup verification | How often you take a backup, in hours. The System check then says when one is late. |
| KALMEX_GOOGLE_BASE | web, background | Optional override | For tests | Sends every call to Google to a stand-in on this computer. Leave it unset. |
| KALMEX_MAIL_CAPTURE_DIR | web, background | Optional override | For tests | Writes every mail into this folder and sends none. Leave it unset: an installation refuses to start with it. |
| KALMEX_DB_LINES | web, background | Optional override | Database | How many database calls one program has under way at once. Default 3, and 2 for the background program. |
| KALMEX_DB_AWAY_SECONDS | web, background | Optional override | Database | How long the record of a paid call waits for a database that does not answer. Default 300 seconds. |
| KALMEX_STRICT_SERVICE_SCOPE | web, background | Optional override | For developers | Set 0 to log a use of the service key outside a named scope instead of refusing it. Leave it unset. |
| SUPABASE_JWT_SECRET | web, background | Optional override | Sign-in | Checks the tokens of people who signed in. There is no standard value: the installer makes a random one. Without one the sign-in service is asked each time. |
| KALMEX_FLAGS_FIRST_WAIT | web, background | Optional override | Switches | How long the first question after a start waits for the switches below. Default 1.5 seconds. |
| KALMEX_FLAGS_REFRESH_SECONDS | web, background | Optional override | Switches | How old the copy of the switches may get before the program reads them again. Default 15 seconds. |
| KALMEX_LOG_DIR | web, background | Optional override | Logs | The folder of the log files. Without it they go into the folder logs of the program; - writes none. |
| GIT_SHA | web, background | Optional override | Version | The commit you built from, shown as the version. Without it the version of the package is shown. |
| KALMEX_RELEASE | web, background | Optional override | Version | Leave it unset in the Docker installation: there it is part of the names of the images, which keep two versions apart. Without Docker the worker reports it as its version. |
| KALMEX_ENVIRONMENT or ENVIRONMENT | web, background | Optional override | Server rules | production on an installation: the Docker installation sets it. Without it the program takes itself for a developer's copy. |
| KALMEX_SELF_HOST | web, background | Optional override | Server rules | 1 on your own installation. The installer sets it. |
| KALMEX_SELF_HOSTED_LOCAL_MODELS | web, background | Optional override | Models on your own computer | 1 lets Kalmex call a model on this computer or in your network. The installer sets it. |
| KALMEX_LINK_SECRET | web, background | Optional override | Recovery codes and mail links | Signs them. There is no standard value: without one a key is made from the service key. Set it once, older codes and links stop working when it changes. |
| KALMEX_MONTHLY_AI_BUDGET_USD | web, background | Optional override | Cost of the AI | What a business that set no limit of its own may spend in a month, in US dollars. Default 150. |
| KALMEX_USAGE_METER | web, background | Optional override | Cost of the AI | Set 0 to count no cost. The monthly limit then holds nothing back. |
| KALMEX_USAGE_PROVIDER_HOSTS | web, background | Optional override | For tests | More addresses whose calls are counted, as JSON: {"host:port": "provider"}. |

## Switches

A switch is on or off for the whole installation. It is a row in the database, not a setting of the environment.

| Switch | At first | When it is on |
|---|---|---|
| agent_web_search | on | Kalmex searches the web. |
| agent_page_reading | on | Kalmex opens and reads web pages. It needs the web search. |
| connections | on | Gmail and Google Calendar can be connected and used. |
| soft_delete | on | A deleted item can be brought back for 30 days. |
| two_step_required | off | Owners and admins must set up two-step sign-in before they go on. |
| advanced_settings | off | Settings shows the page Advanced, with the keys of Tavily and Perplexity. |

In a Docker installation this line switches one on:

```sh
docker compose exec db psql -h 127.0.0.1 -U postgres -c "insert into kalmex_feature_flags (key, enabled, everyone) values ('advanced_settings', true, true) on conflict (key) do update set enabled = true, everyone = true"
```

The same line with `false` switches it off:

```sh
docker compose exec db psql -h 127.0.0.1 -U postgres -c "insert into kalmex_feature_flags (key, enabled, everyone) values ('advanced_settings', false, false) on conflict (key) do update set enabled = false, everyone = false"
```

Wait 15 seconds, then load Kalmex anew in the browser. If the change does not show, load it once more.

## Sign-in with Google or Apple

The sign-in page shows a button for each of the two that the sign-in service knows. None is set up by the installer. Give the service `auth` these settings in `compose.override.yaml` (for Apple the same names with `APPLE`):

```yaml
services:
  auth:
    environment:
      GOTRUE_EXTERNAL_GOOGLE_ENABLED: "true"
      GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID: "..."
      GOTRUE_EXTERNAL_GOOGLE_SECRET: "..."
      GOTRUE_EXTERNAL_GOOGLE_REDIRECT_URI: "<address of Kalmex>/supabase/auth/v1/callback"
```

Register the same redirect address at the provider. The project has not tried this with a real provider.
