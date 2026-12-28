"""Runtime inventory. Only names and feature descriptions leave the process."""
import os
from dataclasses import dataclass

WEB, BACKGROUND = 'web', 'background'
INSTALL = 'self-hosted install'      # read by the Compose file and its set-up step, not by the backend
BOTH = (WEB, BACKGROUND)


@dataclass(frozen=True)
class Setting:
    name: str
    programs: tuple
    effect: str
    how: str
    required: bool = False
    alias: str = ''
    compose: str | None = None
    default: bool = False
    group: str = ''
    instead: str = ''      # nothing is missing here when this other setting is there

    def present(self, env):
        return any((env.get(k) or '').strip() for k in (self.name, self.alias) if k)


def defaults(names, programs, feature):
    return [Setting(name, programs, feature, 'Keep the built-in default or set an override.', default=True)
            for name in names.split()]


SETTINGS = (
    Setting('SUPABASE_URL', BOTH, 'Database access', 'Use the project API URL.', True),
    Setting('SUPABASE_SERVICE_ROLE_KEY', BOTH, 'Server operations', 'Use the project service key.', True),
    Setting('SUPABASE_ANON_KEY', BOTH, 'Signed-in database access', 'Use the public project key.', True,
            'SUPABASE_PUBLISHABLE_KEY'),
    Setting('KALMEX_VAULT_KEYS', BOTH, 'Encrypted connections', 'Install the vault key ring.', True, 'KALMEX_VAULT_KEY'),
    Setting('ALLOWED_ORIGIN', (WEB,), 'Browser access', 'Use the exact address of the web app.', True),
    Setting('KALMEX_OPERATOR_ID', (WEB,), 'Operator audit', 'Name the operator of the server.', True),
    Setting('KALMEX_APP_URL', BOTH, 'Account links', 'Use the web app address.', compose='${KALMEX_ORIGIN:-http://localhost:${KALMEX_PORT:-8080}}'),
    Setting('KALMEX_BACKEND_URL', BOTH, 'Account connection callbacks', 'Use the public API address.', compose='${KALMEX_ORIGIN:-http://localhost:${KALMEX_PORT:-8080}}/api'),
    Setting('GOOGLE_OAUTH_CLIENT_ID', BOTH, 'Gmail and Calendar', 'Add the web client ID from Google Cloud.', compose='', group='google'),
    Setting('GOOGLE_OAUTH_CLIENT_SECRET', BOTH, 'Gmail and Calendar', 'Add the matching client secret.', compose='', group='google'),
    Setting('KALMEX_MAIL_API_URL', BOTH, 'Account notifications', 'Send over the web instead of SMTP, for hosts that block mail ports: the address of the mail service, for example https://api.resend.com/emails. Uses the sender address below.', compose='${KALMEX_MAIL_API_URL:-}', group='mail', instead='KALMEX_SMTP_HOST'),
    Setting('KALMEX_MAIL_API_KEY', BOTH, 'Account notifications', 'Add the key of that mail service.', compose='${KALMEX_MAIL_API_KEY:-}', group='mail', instead='KALMEX_SMTP_HOST'),
    Setting('KALMEX_SMTP_HOST', BOTH, 'Account notifications', 'Add your mail server (also used by the sign-in service).', compose='${KALMEX_SMTP_HOST:-}', group='mail', instead='KALMEX_MAIL_API_URL'),
    Setting('KALMEX_SMTP_PORT', BOTH, 'Account notifications', 'Add its port: 587 (STARTTLS) or 465 (TLS).', compose='${KALMEX_SMTP_PORT:-587}', default=True),
    Setting('KALMEX_SMTP_USER', BOTH, 'Account notifications', 'Add the mail account name, if the server asks for one.', compose='${KALMEX_SMTP_USER:-}', group='mail', default=True),
    Setting('KALMEX_SMTP_PASSWORD', BOTH, 'Account notifications', 'Add the mail account password, if the server asks for one.', compose='${KALMEX_SMTP_PASSWORD:-}', group='mail', default=True),
    Setting('KALMEX_SMTP_FROM', BOTH, 'Account notifications', 'Add the sender address.', compose='${KALMEX_SMTP_FROM:-}', group='mail'),
    Setting('KALMEX_SMTP_PLAIN_HOSTS', BOTH, 'Account notifications', 'Name your own mail catcher only if it has no TLS (exact host names, comma list). Never used with a login.', compose='${KALMEX_SMTP_PLAIN_HOSTS:-}', group='mail', default=True),
    Setting('KALMEX_ALLOW_SIGNUP', (INSTALL,), 'New accounts', 'Sign-up closes after the first account. Set true to open it for more people, remove it to close it again.'),
    Setting('KALMEX_TRUSTED_PROXY', (INSTALL,), 'Visitor addresses', 'Only when your own proxy stands in front: the network it reaches Kalmex from. See the README.'),
    Setting('KALMEX_EMAIL_LOGO_URL', BOTH, 'Custom email logo', 'Use a public HTTPS PNG address.', compose='', default=True),
    Setting('KALMEX_BACKUP_MANIFEST', (WEB,), 'Backup verification', 'Mount the verified manifest and set its path.'),
    Setting('KALMEX_VERSION', (WEB,), 'Update checks', 'Set the installed version.'),
    Setting('KALMEX_LATEST_APP_VERSION_WEB', (WEB,), 'Update checks', 'Set the latest web version.'),
    Setting('KALMEX_GEOIP_CSV', BOTH, 'Country on sign-in notices', 'Mount a country database and set its path.'),
    Setting('KALMEX_ERROR_DSN', BOTH, 'External error reports', 'Set the error tracker address.', alias='SENTRY_DSN'),
    Setting('KALMEX_CUSTOM_TOOLS', BOTH, 'Your own tools', 'Set 0 to switch off the tools in backend/custom_tools (docs/EXTENDING.md), 1 to switch them on. Without it they are on for a self-hosted install and off on a hosted server.', compose='${KALMEX_CUSTOM_TOOLS:-}', default=True),
    Setting('KALMEX_CUSTOM_TOOLS_DIR', BOTH, 'Your own tools', 'Read the tools from another folder.', default=True),
    *defaults('KALMEX_WORKER_CONCURRENCY KALMEX_WORKER_LEASE_SECONDS KALMEX_JOB_RETRY_SECONDS '
              'KALMEX_WORKER_HEARTBEAT_SECONDS KALMEX_WORKER_POLL_SECONDS KALMEX_WORKER_PER_WORKSPACE',
              (BACKGROUND,), 'Job scheduling'),
    *defaults('KALMEX_SIGN_IN_ALERTS KALMEX_SIGN_IN_CHECK_SECONDS KALMEX_SIGN_IN_SETTLE_SECONDS '
              'GMAIL_FROM INBOUND_ADDRESSES LEADS_DIGEST_TO', BOTH, 'Mail delivery policy'),
    *defaults('KALMEX_APP_UPDATE_URL KALMEX_MIN_APP_VERSION KALMEX_LATEST_APP_VERSION KALMEX_MOBILE_APP_PLAN '
              'KALMEX_MIN_APP_VERSION_WEB KALMEX_MIN_APP_VERSION_IOS KALMEX_MIN_APP_VERSION_ANDROID '
              'KALMEX_LATEST_APP_VERSION_IOS KALMEX_LATEST_APP_VERSION_ANDROID KALMEX_APP_UPDATE_URL_IOS '
              'KALMEX_APP_UPDATE_URL_ANDROID', (WEB,), 'Client version policy'),
    *defaults('KALMEX_PASSWORD_COUNT KALMEX_WS_RECHECK_SECONDS KALMEX_WS_ACCESS_EVENTS_SECONDS '
              'KALMEX_WORKER_INLINE KALMEX_PREVIEW_ORIGINS SITE_ORIGINS KALMEX_TRUST_PROXY ADMIN_TOKEN '
              'KALMEX_GATE_SECRET KALMEX_STAGING_GATE_TOKEN KALMEX_RATE_PLAN KALMEX_RATE_LIMITS '
              'KALMEX_BACKUP_INTERVAL_HOURS', (WEB,), 'Server access and security policy'),
    *defaults('KALMEX_GOOGLE_BASE KALMEX_MAIL_CAPTURE_DIR', BOTH, 'Test substitutes only. Leave unset outside tests.'),
    *defaults('KALMEX_DB_LINES KALMEX_DB_AWAY_SECONDS KALMEX_DATABASE_URL KALMEX_STRICT_SERVICE_SCOPE '
              'SUPABASE_JWT_SECRET KALMEX_FLAGS_FIRST_WAIT KALMEX_FLAGS_REFRESH_SECONDS', BOTH, 'Database and sessions'),
    *defaults('KALMEX_LOG_DIR KALMEX_LOG_RETENTION_DAYS KALMEX_LOG_STORE KALMEX_LOG_STORE_LEVEL '
              'KALMEX_CI_STATUS KALMEX_CI_RUN_URL GIT_SHA RAILWAY_ENVIRONMENT_NAME RAILWAY_GIT_COMMIT_SHA '
              'RAILWAY_REPLICA_ID KALMEX_RELEASE KALMEX_ENVIRONMENT ENVIRONMENT KALMEX_PROCESS '
              'KALMEX_SELF_HOST KALMEX_SELF_HOSTED_LOCAL_MODELS', BOTH, 'Runtime and logging'),
    *defaults('KALMEX_FIGURE_SECRET KALMEX_LINK_SECRET', BOTH, 'Signing with a separate key'),
    *defaults('KALMEX_AGENT_TURN_MAX_CALLS KALMEX_CONVERSATION_TURN_BUDGET_USD KALMEX_MONTHLY_AI_BUDGET_USD '
              'KALMEX_USAGE_METER KALMEX_USAGE_PROVIDER_HOSTS', BOTH, 'Usage and cost policy'),
)


def settings_for(program):
    return [s for s in SETTINGS if program in s.programs]


def require(program, env=None):
    env = os.environ if env is None else env
    missing = [s.name for s in settings_for(program) if s.required and not s.present(env)]
    if missing:
        raise RuntimeError('Missing ' + program + ' settings: ' + ', '.join(missing))


def configured(program):
    return [s.name for s in settings_for(program) if s.present(os.environ)]
