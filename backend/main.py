from voice_worker.log_security import install as install_log_security
install_log_security()

from fastapi import FastAPI, Header
from services.security_config import settings as security_settings
from fastapi.middleware.cors import CORSMiddleware
from services.auth import AuthGate
from services.supabase_client import service_scope
from fastapi.exceptions import RequestValidationError

from starlette.exceptions import HTTPException as StarletteHTTPException
from services.refusals import refusal_response, refusal_validation
from routers import workspaces as workspaces_router
from routers import account_security as account_security_router
from routers import auth
from routers import workspace_settings as workspace_settings_router
from routers import profile_picture
from services.business_profile.routes import router as business_profile_router
from services.customers.routes import router as customers_router
from routers import ai_models as ai_models_router   # the model router
from routers import system_check as system_check_router
from routers import chats as chats_router
from routers import brain as brain_router
from routers import connections as connections_router
from contextlib import asynccontextmanager
import os
import logging
import asyncio


# Feature 12.1: every log line is one JSON object with time, business, person and request id, written to
# standard output and the local log (services/logs.py); errors also go to the error tracker when its DSN
# is set.
from services.logs import configure as configure_logs, RequestIdMiddleware, ErrorCapture
configure_logs(process="web")
# Feature 2.3: every HTTP call to a paid provider, from any module, is reserved, measured and settled in the
# usage ledger of the business it is made for (services/usage/meter.py).
from services.usage.meter import install as install_usage_meter
install_usage_meter()

logger = logging.getLogger(__name__)


# Feature 1.4: the background loops that used to run here (25 owner-bound `while True` loops) are
# schedules of the job worker now, a process of its own (backend/worker.py): one dispatcher queues each
# schedule per business on its own clock, the worker runs the jobs fairly, crash-safe and inside each
# business (services/background/). The web server only answers requests. LOOPS.md in
# docs/evidence/s11 maps every old loop to its schedule.


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Feature 1.2: start-up work runs outside any request, as a reviewed service-key scope
    # (services/service_key_allowlist.py): 'startup:...' for one-shot housekeeping.
    with service_scope("startup:lifespan"):
        async with _lifespan_body(app):
            yield


async def _vault_startup():
    from services import vault
    try:
        with service_scope("startup:vault_check"):
            problem = vault.ring_problem()
            if problem:
                logger.warning("vault: %s; stored keys need re-entry until it is fixed", problem)
            counts = await asyncio.to_thread(vault.check_all)
            if vault.configured() and counts.get("ok"):
                await asyncio.to_thread(vault.rotate)
    except Exception as e:  # noqa: BLE001 - the app keeps running; keys read as not set
        logger.warning("vault start-up check failed: %s", type(e).__name__)


async def _inline_worker(stop: asyncio.Event):
    """KALMEX_WORKER_INLINE=1 (a single-process local or self-hosted install, never a deployed release): the
    job worker runs inside this process instead of beside it. A deploy runs it as its own service
    (backend/worker.py, the "worker" service of .railway/railway.ts, deployed with every release)."""
    import contextvars
    from services.background.worker import Worker, register_builtin
    register_builtin()
    await asyncio.get_running_loop().create_task(Worker(inline=True).run(stop), context=contextvars.Context())


@asynccontextmanager
async def _lifespan_body(app: FastAPI):
    # CONTRACT 18.48 L2: a bad default month cap stops the start (it never reaches a request)
    from services.runtime_settings import require, WEB
    require(WEB)
    from services.usage.ledger import check_settings
    check_settings()

    from services.security_rates import require_proxy_configuration
    require_proxy_configuration()

    from services.operator_audit import operator_id
    try:
        operator_id(os.environ)
    except RuntimeError as exc:
        logger.error('%s', exc)
        raise
    # Phase 4 nervous system: capture ERRORs into the in-process ring (inspect_system area='self')
    from services.error_ring import install as _install_ring
    _install_ring()
    # Feature 1.3: the key vault. A wrong or missing master key never stops the start: the check marks
    # the values it cannot open "needs re-entry" (and opens them again once the right key is back);
    # values still under an older master key are re-encrypted with the active one.
    asyncio.create_task(_vault_startup())
    # The operator's switches are read before the first request: an answer "switched off" may only come from a switch
    # that was read. A database that does not answer within this time never stops the start (feature_flags retries).
    from services.feature_flags import store as _switches
    if not await asyncio.to_thread(_switches.refresh_now, 10.0):
        logger.warning('the switches were not read at the start; they are read again with the next request')
    # Tests never run inside production. CI runs every test before a change can reach
    # main; the deploy stamps that verdict into the environment (services/error_ring.guard_results).
    from services.mind import jobs as mind_jobs
    from services import task_calendar
    tasks = [asyncio.create_task(mind_jobs.recover()), asyncio.create_task(task_calendar.follower())]
    stop_worker = asyncio.Event()
    if os.getenv("KALMEX_WORKER_INLINE", "").lower() in {"1", "true", "on"}:
        if os.getenv("KALMEX_RELEASE"):
            # a release of the pipeline (it stamps KALMEX_RELEASE): the worker is its own service there,
            # deployed and rolled back with the backend (tools/release); inline is for local installs only
            logger.error("KALMEX_WORKER_INLINE is ignored on a deployed release: the worker service runs the jobs")
        else:
            tasks.append(asyncio.create_task(_inline_worker(stop_worker)))
    # S111: no Telegram webhook registration at start (Telegram is not a built Kalmex feature)
    from services.provider_http import tls
    tasks.append(asyncio.create_task(asyncio.to_thread(tls)))      # so the first person does not wait for it
    yield
    stop_worker.set()
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks,return_exceptions=True)
    from services.provider_http import close as close_provider_connections
    await close_provider_connections()


try:
    _security = security_settings()
except (RuntimeError, ValueError) as exc:
    logger.error('%s', exc)
    raise
app = FastAPI(title="Kalmex", lifespan=lifespan, docs_url=_security['docs'],
              redoc_url='/redoc' if _security['docs'] else None, openapi_url=_security['openapi'])
_ORIGINS, _PREVIEW_RE = _security['origins'], _security['preview']
from services.security_errors import install
install(app)

# THE ONE AUTH HELPER: every request and WebSocket passes the gate before any route
# code runs (services/auth.py). Added first, so CORS stays the outer layer and preflights and refusals
# still carry CORS headers.
# Feature 12.1: an unhandled error is logged inside the request's business (innermost, so the gate has
# set it), and every request carries a request id from the outermost layer in.
app.add_middleware(ErrorCapture)
app.add_middleware(AuthGate)
from services.app_version import AppVersionGate
app.add_middleware(AppVersionGate)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_ORIGINS,
    allow_origin_regex=_PREVIEW_RE or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-Id"],
)
app.add_middleware(RequestIdMiddleware)
# Feature 1.3: no response body ever carries a key the vault decrypted (the outermost layer).
from services.vault import SecretScrubber  # noqa: E402
app.add_middleware(SecretScrubber)

# every refusal of every route leaves as a code, never words (services/refusals.py)
app.add_exception_handler(StarletteHTTPException, refusal_response)
app.add_exception_handler(RequestValidationError, refusal_validation)
app.include_router(workspaces_router.router)   # businesses, members, roles, invites, switching
from routers import recovery
app.include_router(recovery.router)
from routers.security_login import router as security_login_router  # noqa: E402
app.include_router(security_login_router)   # password sign-in through the account count (S87 login lock)
app.include_router(account_security_router.router)   # two-step sign-in, sessions, devices, alerts
from routers import agent as agent_router
import services.agent.handlers  # noqa: E402,F401 - the agent's approved actions are registered with S14's approvals
for route in (agent_router.router, auth.router):
    app.include_router(route)
from routers import metrics
app.include_router(metrics.router)
from routers import saved_decks
app.include_router(saved_decks.router)
app.include_router(business_profile_router)
app.include_router(profile_picture.router)
app.include_router(customers_router)
app.include_router(workspace_settings_router.router)   # workspace settings, connections and keys; own preferences
from routers import self_host
app.include_router(self_host.router)
app.include_router(ai_models_router.router)   # the model picker, job type models, one request, the request log
app.include_router(connections_router.router)   # connected accounts: connect, check, reconnect, disconnect
app.include_router(system_check_router.router)   # System check: registry-derived subsystem sweep
app.include_router(chats_router.router)         # the chat list: titles, search, delete
app.include_router(brain_router.router)         # the chat's model choice and public status
from routers import history as history_router
app.include_router(history_router.router)   # Chat history: threads, pages, saved results
from routers import brain_v2 as brain_v2_router
app.include_router(brain_v2_router.router)  # the brain redesign's new flow: the chat's one path, no switch
from routers import models as models_router  # noqa: E402
app.include_router(models_router.router)  # S10 - MODEL-SELECTOR-M2: the one model setting's writes (design 5.5)
from routers import money as money_router      # noqa: E402
app.include_router(money_router.router)      # Today's FX rate, so the browser and the backend
                                             # never count the same order at two rates
from routers import usage as usage_router  # noqa: E402
app.include_router(usage_router.router)  # feature 2.3: usage, spending cap, receipts, estimates
from routers import tasks as tasks_router  # noqa: E402
app.include_router(tasks_router.router)
from routers import deck as deck_router  # noqa: E402
app.include_router(deck_router.router)  # the numbers, the day and the mails of the Command deck
from routers import background as background_router  # noqa: E402
app.include_router(background_router.router)  # feature 1.4: the business's jobs, schedules and quiet hours


@app.get("/health")
def health(x_admin_token: str | None = Header(default=None)):
    # Feature 12.1 (test 3): the public answer is status and version only (services/health.py).
    # Everything else - the deployed identity, CI's test verdict for this commit (stamped in by the
    # deploy; tests never run inside production, feature 1.5), error counts, the last error lines and
    # the mail round - is shown only with the admin token: it can name one business's data.
    from services.health import public_status, admin_details_allowed
    if not admin_details_allowed(x_admin_token):
        return public_status()
    from services.error_ring import version, error_count
    from services.geo import proxy_trusted
    out = {**public_status(), "name": "Kalmex", **version()}
    out["git_sha"] = os.getenv("GIT_SHA", "")
    extra = getattr(app.state, "deployment_health", None)
    if extra:
        out.update(extra())
    out['trust_proxy'] = proxy_trusted()
    out["errors_since_deploy"] = error_count()
    # S123 - LIVE-L2: the live channel's watcher (idle, ok or failing): while it fails, live lines are stale until
    # their window ends and they read their notes again
    try:
        from services.live import watch as live_watch
        out["watchers"] = {"live_marks": live_watch.status()}
    except Exception:
        out["watchers"] = {"live_marks": {"state": "unknown"}}
    # A COUNT OF ERRORS IS NOT A DIAGNOSIS. "errors_since_deploy: 31" sends whoever reads it to the
    # server's logs. The last few lines, truncated, answer it here.
    try:
        from services.error_ring import recent_errors
        out["last_errors"] = [((e.get("logger") or "") + ": " + (e.get("msg") or ""))[:170]
                              for e in (recent_errors(3) or [])]
    except Exception:
        pass
    return out



from routers import app_version, flags
app.include_router(flags.router)
app.include_router(app_version.router)

# Feature 12.1: the EU copy of the logs carries the business, person and request id (services/logs.py).
from services.logs import keep_eu_copy  # noqa: E402
keep_eu_copy()
