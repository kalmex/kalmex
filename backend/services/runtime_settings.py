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


def override(name, programs, effect, how, **more):
    """A setting the program runs without: `how` says what it does and what holds when it is absent."""
    return Setting(name, programs, effect, how, default=True, **more)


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
    override('KALMEX_WORKER_CONCURRENCY', (BACKGROUND,), 'Background jobs', 'How many jobs run at the same time. Default 4.'),
    override('KALMEX_WORKER_PER_WORKSPACE', (BACKGROUND,), 'Background jobs', 'How many of them may belong to one business. Default 2.'),
    override('KALMEX_WORKER_POLL_SECONDS', (BACKGROUND,), 'Background jobs', 'How often the worker looks for a new job. Default 2 seconds.'),
    override('KALMEX_WORKER_LEASE_SECONDS', (BACKGROUND,), 'Background jobs', 'A job whose worker gave no sign for three times as long is taken over by another worker. Default 60 seconds.'),
    override('KALMEX_WORKER_HEARTBEAT_SECONDS', (BACKGROUND,), 'System check', 'How often the worker reports that it runs. Default 90 seconds. Over 120 the System check takes it for stopped.'),
    override('KALMEX_JOB_RETRY_SECONDS', (BACKGROUND,), 'Background jobs', 'The pause before a failed job is tried again; it grows with each try. Default 30 seconds.'),
    override('KALMEX_SIGN_IN_ALERTS', BOTH, 'Mail about a new sign-in', 'Set 0 to send none. Without it they are sent once a mail server is set.'),
    override('KALMEX_SIGN_IN_CHECK_SECONDS', BOTH, 'Mail about a new sign-in', 'How often the worker looks for new sign-ins. Default 30 seconds.'),
    override('KALMEX_SIGN_IN_SETTLE_SECONDS', BOTH, 'Mail about a new sign-in', 'How long a browser has to name itself before its sign-in counts as unknown. Default 120 seconds.'),
    override('KALMEX_MIN_APP_VERSION_WEB', (WEB,), 'Update checks', 'The oldest version of the web page that is still served: an older open page is asked to reload. Without it every version is.'),
    override('KALMEX_WS_ACCESS_EVENTS_SECONDS', (WEB,), 'Live page', 'How soon an open page notices that its person left the business or has another role. Default 1 second.'),
    override('KALMEX_WORKER_INLINE', (WEB,), 'For developers', 'Set 1 to run the background jobs inside the web program. An installation has a worker of its own.'),
    override('SITE_ORIGINS', (WEB,), 'Browser access', 'More web addresses whose pages may call the server, separated by commas. The Docker installation sets its own address.'),
    override('KALMEX_TRUST_PROXY', (WEB,), 'Visitor addresses', 'Set 1 when a proxy in front passes on the address of the visitor. The Docker installation sets it.'),
    override('ADMIN_TOKEN', (WEB,), 'Key rotation and server details', 'Opens `/admin/vault/rotate`, `/admin/vault/check` and the details of `/health`, sent in the header X-Admin-Token. There is no standard value: the installer makes a random one, and without one these addresses refuse everything.'),
    override('KALMEX_RATE_LIMITS', (WEB,), 'Requests per minute', 'Set 0 to switch the limits off.'),
    override('KALMEX_RATE_BUSINESS_RPM', (WEB,), 'Requests per minute', 'The limit of a whole business. Default 600.'),
    override('KALMEX_RATE_PERSON_RPM', (WEB,), 'Requests per minute', 'The limit of one person in a business. Default 300.'),
    override('KALMEX_BACKUP_INTERVAL_HOURS', (WEB,), 'Backup verification', 'How often you take a backup, in hours. The System check then says when one is late.'),
    override('KALMEX_GOOGLE_BASE', BOTH, 'For tests', 'Sends every call to Google to a stand-in on this computer. Leave it unset.'),
    override('KALMEX_MAIL_CAPTURE_DIR', BOTH, 'For tests', 'Writes every mail into this folder and sends none. Leave it unset: an installation refuses to start with it.'),
    override('KALMEX_DB_LINES', BOTH, 'Database', 'How many database calls one program has under way at once. Default 3, and 2 for the background program.'),
    override('KALMEX_DB_AWAY_SECONDS', BOTH, 'Database', 'How long the record of a paid call waits for a database that does not answer. Default 300 seconds.'),
    override('KALMEX_STRICT_SERVICE_SCOPE', BOTH, 'For developers', 'Set 0 to log a use of the service key outside a named scope instead of refusing it. Leave it unset.'),
    override('SUPABASE_JWT_SECRET', BOTH, 'Sign-in', 'Checks the tokens of people who signed in. There is no standard value: the installer makes a random one. Without one the sign-in service is asked each time.'),
    override('KALMEX_FLAGS_FIRST_WAIT', BOTH, 'Switches', 'How long the first question after a start waits for the switches below. Default 1.5 seconds.'),
    override('KALMEX_FLAGS_REFRESH_SECONDS', BOTH, 'Switches', 'How old the copy of the switches may get before the program reads them again. Default 15 seconds.'),
    override('KALMEX_LOG_DIR', BOTH, 'Logs', 'The folder of the log files. Without it they go into the folder logs of the program; - writes none.'),
    override('GIT_SHA', BOTH, 'Version', 'The commit you built from, shown as the version. Without it the version of the package is shown.'),
    override('KALMEX_RELEASE', BOTH, 'Version', 'Leave it unset in the Docker installation: there it is part of the names of the images, which keep two versions apart. Without Docker the worker reports it as its version.'),
    override('KALMEX_ENVIRONMENT', BOTH, 'Server rules', "production on an installation: the Docker installation sets it. Without it the program takes itself for a developer's copy.", alias='ENVIRONMENT', compose='production'),
    override('KALMEX_SELF_HOST', BOTH, 'Server rules', '1 on your own installation. The installer sets it.'),
    override('KALMEX_SELF_HOSTED_LOCAL_MODELS', BOTH, 'Models on your own computer', '1 lets Kalmex call a model on this computer or in your network. The installer sets it.'),
    override('KALMEX_LINK_SECRET', BOTH, 'Recovery codes and mail links', 'Signs them. There is no standard value: without one a key is made from the service key. Set it once, older codes and links stop working when it changes.'),
    override('KALMEX_MONTHLY_AI_BUDGET_USD', BOTH, 'Cost of the AI', 'What a business that set no limit of its own may spend in a month, in US dollars. Default 150.'),
    override('KALMEX_USAGE_METER', BOTH, 'Cost of the AI', 'Set 0 to count no cost. The monthly limit then holds nothing back.'),
    override('KALMEX_USAGE_PROVIDER_HOSTS', BOTH, 'For tests', 'More addresses whose calls are counted, as JSON: {"host:port": "provider"}.'),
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
