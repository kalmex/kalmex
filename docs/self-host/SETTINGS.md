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
| KALMEX_WORKER_CONCURRENCY | background | Optional override | Job scheduling | Keep the built-in default or set an override. |
| KALMEX_WORKER_LEASE_SECONDS | background | Optional override | Job scheduling | Keep the built-in default or set an override. |
| KALMEX_JOB_RETRY_SECONDS | background | Optional override | Job scheduling | Keep the built-in default or set an override. |
| KALMEX_WORKER_HEARTBEAT_SECONDS | background | Optional override | Job scheduling | Keep the built-in default or set an override. |
| KALMEX_WORKER_POLL_SECONDS | background | Optional override | Job scheduling | Keep the built-in default or set an override. |
| KALMEX_WORKER_PER_WORKSPACE | background | Optional override | Job scheduling | Keep the built-in default or set an override. |
| KALMEX_SIGN_IN_ALERTS | web, background | Optional override | Mail delivery policy | Keep the built-in default or set an override. |
| KALMEX_SIGN_IN_CHECK_SECONDS | web, background | Optional override | Mail delivery policy | Keep the built-in default or set an override. |
| KALMEX_SIGN_IN_SETTLE_SECONDS | web, background | Optional override | Mail delivery policy | Keep the built-in default or set an override. |
| GMAIL_FROM | web, background | Optional override | Mail delivery policy | Keep the built-in default or set an override. |
| INBOUND_ADDRESSES | web, background | Optional override | Mail delivery policy | Keep the built-in default or set an override. |
| LEADS_DIGEST_TO | web, background | Optional override | Mail delivery policy | Keep the built-in default or set an override. |
| KALMEX_APP_UPDATE_URL | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_MIN_APP_VERSION | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_LATEST_APP_VERSION | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_MOBILE_APP_PLAN | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_MIN_APP_VERSION_WEB | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_MIN_APP_VERSION_IOS | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_MIN_APP_VERSION_ANDROID | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_LATEST_APP_VERSION_IOS | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_LATEST_APP_VERSION_ANDROID | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_APP_UPDATE_URL_IOS | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_APP_UPDATE_URL_ANDROID | web | Optional override | Client version policy | Keep the built-in default or set an override. |
| KALMEX_PASSWORD_COUNT | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_WS_RECHECK_SECONDS | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_WS_ACCESS_EVENTS_SECONDS | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_WORKER_INLINE | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_PREVIEW_ORIGINS | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| SITE_ORIGINS | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_TRUST_PROXY | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| ADMIN_TOKEN | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_GATE_SECRET | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_STAGING_GATE_TOKEN | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_RATE_PLAN | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_RATE_LIMITS | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_BACKUP_INTERVAL_HOURS | web | Optional override | Server access and security policy | Keep the built-in default or set an override. |
| KALMEX_GOOGLE_BASE | web, background | Optional override | Test substitutes only. Leave unset outside tests. | Keep the built-in default or set an override. |
| KALMEX_MAIL_CAPTURE_DIR | web, background | Optional override | Test substitutes only. Leave unset outside tests. | Keep the built-in default or set an override. |
| KALMEX_DB_LINES | web, background | Optional override | Database and sessions | Keep the built-in default or set an override. |
| KALMEX_DB_AWAY_SECONDS | web, background | Optional override | Database and sessions | Keep the built-in default or set an override. |
| KALMEX_DATABASE_URL | web, background | Optional override | Database and sessions | Keep the built-in default or set an override. |
| KALMEX_STRICT_SERVICE_SCOPE | web, background | Optional override | Database and sessions | Keep the built-in default or set an override. |
| SUPABASE_JWT_SECRET | web, background | Optional override | Database and sessions | Keep the built-in default or set an override. |
| KALMEX_FLAGS_FIRST_WAIT | web, background | Optional override | Database and sessions | Keep the built-in default or set an override. |
| KALMEX_FLAGS_REFRESH_SECONDS | web, background | Optional override | Database and sessions | Keep the built-in default or set an override. |
| KALMEX_LOG_DIR | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_LOG_RETENTION_DAYS | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_LOG_STORE | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_LOG_STORE_LEVEL | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_CI_STATUS | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_CI_RUN_URL | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| GIT_SHA | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| RAILWAY_ENVIRONMENT_NAME | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| RAILWAY_GIT_COMMIT_SHA | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| RAILWAY_REPLICA_ID | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_RELEASE | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_ENVIRONMENT | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| ENVIRONMENT | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_PROCESS | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_SELF_HOST | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_SELF_HOSTED_LOCAL_MODELS | web, background | Optional override | Runtime and logging | Keep the built-in default or set an override. |
| KALMEX_FIGURE_SECRET | web, background | Optional override | Signing with a separate key | Keep the built-in default or set an override. |
| KALMEX_LINK_SECRET | web, background | Optional override | Signing with a separate key | Keep the built-in default or set an override. |
| KALMEX_AGENT_TURN_MAX_CALLS | web, background | Optional override | Usage and cost policy | Keep the built-in default or set an override. |
| KALMEX_CONVERSATION_TURN_BUDGET_USD | web, background | Optional override | Usage and cost policy | Keep the built-in default or set an override. |
| KALMEX_MONTHLY_AI_BUDGET_USD | web, background | Optional override | Usage and cost policy | Keep the built-in default or set an override. |
| KALMEX_USAGE_METER | web, background | Optional override | Usage and cost policy | Keep the built-in default or set an override. |
| KALMEX_USAGE_PROVIDER_HOSTS | web, background | Optional override | Usage and cost policy | Keep the built-in default or set an override. |
