"""
API module for Echo Speak.
Provides FastAPI server for REST API access.
"""

import os
import sys
import asyncio
import hmac
import ipaddress
import math
import re
import threading
import time
from contextlib import asynccontextmanager
from typing import Any

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
# Avoid Tk/matplotlib GUI backends on worker threads (Tcl_AsyncDelete process death).
os.environ.setdefault("MPLBACKEND", "Agg")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fastapi import FastAPI, HTTPException, Response, Request, Header, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from loguru import logger

from collections import OrderedDict, defaultdict


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from version import APP_VERSION
from agent.credential_broker import CredentialBrokerError
from config import (
    SettingsNotInUse,
    config,
    ModelProvider,
)
from api.auth import (
    _ALLOWED_ORIGINS,
    _PUBLIC_AUTH_PATHS,
    _api_auth_ok,
    _api_auth_required_for_host,
    _configured_api_auth_key,
    _extract_api_auth_key_from_headers,
    _get_client_ip,
    _is_local_client,
    _local_request_guard,
)
from api import stream_shutdown
from api.deps import (
    forget_discord_runtime,
    _reconcile_discord_bot_runtime,
    _reconcile_heartbeat_runtime,
    get_agent,
)
from api.routes import (
    capabilities,
    channels,
    chat,
    gateway,
    lean,
    learning,
    media,
    media_runtime,
    memory,
    projects,
    sessions,
    settings,
    system,
)
from api.routes.settings import (
    _autoconfigure_local_provider,
)
from api.routes.system import (
    _WARMUP_GATE,
)


def _start_background_warmup() -> None:
    """Load the heavy chat stack after the server is up, off the startup path.

    The first agent needs langchain, FAISS and the embedding model loaded, and
    the memory store. Doing it here, a moment after readiness, means the UI is
    interactive immediately and the first message rarely waits on imports.
    """
    if os.getenv("ECHOSPEAK_TESTING", "").strip().lower() in {"1", "true", "yes"}:
        return
    if os.getenv("ECHOSPEAK_DISABLE_WARMUP", "").strip().lower() in {"1", "true", "yes"}:
        return

    def warm() -> None:
        # Wait until readiness has been reported once (or 20s), so the heavy
        # imports never hold the import lock while readiness is being checked.
        _WARMUP_GATE.wait(timeout=20)
        time.sleep(1.0)  # let the UI hydrate first
        started = time.perf_counter()
        try:
            get_agent("default")
            logger.info("Background warmup finished in {:.1f}s", time.perf_counter() - started)
        except Exception as exc:
            logger.warning("Background warmup skipped: {}", exc)

    threading.Thread(target=warm, name="echospeak-warmup", daemon=True).start()


# (host, port) that start_server bound; None under TestClient or other ASGI launchers.
_SERVE_ADDRESS: tuple[str, int] | None = None

# The desktop app kills a backend that is still there 5 seconds after it was asked to stop. Running turns get
# TURN_SAVE_SECONDS to save what they have, and open connections are dropped after GRACEFUL_SECONDS.
TURN_SAVE_SECONDS = 2.0
GRACEFUL_SECONDS = 3


def _publish_endpoint() -> None:
    """POSIX: write endpoint.json so the terminal client can attach (agent/endpoint_file.py)."""
    if _SERVE_ADDRESS is None:
        return
    try:
        from agent import endpoint_file
        from api.auth import _api_auth_required_for_host, _configured_api_auth_key
        from config import DATA_DIR

        endpoint_file.write_endpoint(
            _SERVE_ADDRESS[0], _SERVE_ADDRESS[1],
            auth_key=_configured_api_auth_key(),
            auth_required=_api_auth_required_for_host("127.0.0.1"),
            version=APP_VERSION, data_dir=str(DATA_DIR),
        )
    except Exception:
        logger.warning("Endpoint file was not written", exc_info=True)


def _endpoint_watch(stop: "threading.Event") -> None:
    """Restore this backend's endpoint file if it disappears (#213). One stat a minute."""
    while not stop.wait(60):
        if _SERVE_ADDRESS is None:
            return
        try:
            from agent import endpoint_file
            from api.auth import _api_auth_required_for_host, _configured_api_auth_key
            from config import DATA_DIR

            endpoint_file.ensure_endpoint(
                _SERVE_ADDRESS[0], _SERVE_ADDRESS[1], auth_key=_configured_api_auth_key(),
                auth_required=_api_auth_required_for_host("127.0.0.1"), version=APP_VERSION, data_dir=str(DATA_DIR),
            )
        except Exception:
            pass


_ENDPOINT_WATCH_STOP = threading.Event()


def os_delivery_wanted() -> bool:
    """Show reminders through the desktop's notifications from the backend: Linux only, never in tests."""
    return sys.platform.startswith("linux") and os.environ.get("ECHOSPEAK_TESTING") != "1"


def _unpublish_endpoint() -> None:
    if _SERVE_ADDRESS is None:
        return
    try:
        from agent import endpoint_file

        endpoint_file.remove_endpoint()
    except Exception:
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifespan."""
    # The API lifespan is the sole scheduler/coordinator owner in server and
    # desktop processes. Agent instances must not start competing daemons.
    os.environ["ECHOSPEAK_API_RUNTIME"] = "1"
    # Private/Offline mode backstop: refuses internet connections no component's gate approved
    # (agent/privacy.py). In Standard mode it only counts connections.
    from agent import privacy

    privacy.install_backstop()
    try:
        from agent.lean.soul_defaults import refresh_default_soul

        refresh_default_soul()
    except Exception:
        logger.warning("SOUL.md default refresh failed", exc_info=True)
    try:
        from agent import home

        home.ensure()  # ~/.echospeak: your AGENTS.md and skills folder, like ~/.claude and ~/.codex
    except Exception:
        logger.warning("Could not create the ~/.echospeak folder", exc_info=True)
    try:
        onboarding.begin()  # is this someone new? Asked before a local model is picked for them below
    except Exception:
        logger.warning("Could not note whether this is a first start", exc_info=True)
    threading.Thread(target=_autoconfigure_local_provider, name="local-model-autoconfig", daemon=True).start()
    from agent.query_journal import get_query_journal
    get_query_journal()  # Mark interrupted transport logs before any new run can claim an ID.
    try:
        from agent.state import get_state_store

        interrupted = get_state_store().interrupt_running_executions()  # nothing can be running yet
        if interrupted:
            logger.info("Closed {} turn(s) the last run left unfinished; none was started again", interrupted)
    except Exception:
        logger.warning("Could not close turns left unfinished by the last run", exc_info=True)
    try:
        from agent.lean.terminal import reap_orphans

        reap_orphans()  # commands a crashed previous run left going, before any new one starts
    except Exception:
        logger.warning("Could not end commands left running by the last run", exc_info=True)
    from agent.generation_service import recover_pending_jobs
    threading.Thread(target=recover_pending_jobs, name="creation-recovery", daemon=True).start()
    try:
        from agent.companion import service as companion_service

        companion_service.start()  # reads the Claude Code / Codex hook spool; never blocks startup
    except Exception:
        logger.warning("Echo Companion's observer did not start", exc_info=True)
    if os_delivery_wanted():
        # Reminders while no desktop app is open: the backend shows them itself (agent/notifications.py).
        from agent import notifications as _notifications

        threading.Thread(target=_notifications.run_os_delivery, args=(_ENDPOINT_WATCH_STOP,),
                         name="os-notifications", daemon=True).start()
    build_id = (
        os.environ.get("ECHOSPEAK_BUILD_ID")
        or os.environ.get("ECHOSPEAK_DESKTOP_INSTANCE_ID")
        or "dev"
    )
    logger.info(
        "Starting Echo Speak API server build_id={} pid={} data_dir={}",
        build_id,
        os.getpid(),
        os.environ.get("ECHOSPEAK_DATA_DIR") or "",
    )
    gateway.attach_loop(asyncio.get_running_loop())
    # Build the shared memory/embedding owner during readiness so the first
    # user Turn never pays model-load or vector-store initialization latency.
    # Note: prewarm owns the "default" Session agent only. Other Sessions still
    # construct Session-scoped agents on first use; they share StateStore via
    # get_state_store() singleton + phase3 process lock (not duplicate writers).
    if bool(getattr(config, "enable_prewarm", False)):
        try:
            prewarmed_agent = await asyncio.to_thread(get_agent, "default")
            if prewarmed_agent.llm_provider == ModelProvider.LM_STUDIO:
                from agent.model_runtime import ensure_selected_model_ready, resolve_model_profile
                model_id = str(prewarmed_agent._selected_model_id() or "default")
                profile = resolve_model_profile(
                    ModelProvider.LM_STUDIO.value,
                    model_id,
                    {"context_limit": int(getattr(config.local, "context_length", 0) or 32768)},
                )
                await asyncio.to_thread(
                    ensure_selected_model_ready,
                    ModelProvider.LM_STUDIO.value,
                    model_id,
                    base_url=prewarmed_agent.model_runtime.base_url,
                    profile=profile,
                    timeout=float(
                        getattr(config, "turn_understanding_cold_start_timeout_seconds", 120.0)
                        or 120.0
                    ),
                )
            logger.info("Default Session runtime and embeddings prewarmed")
        except Exception as exc:
            logger.warning("Runtime prewarm degraded; startup continues honestly: {}", exc)
    else:
        logger.info("Model prewarming disabled on startup; model loads on demand.")
    await _reconcile_discord_bot_runtime()
    await _reconcile_heartbeat_runtime()
    _start_background_warmup()
    
    # --- Telegram Bot startup (v5.4.0) ---
    from agent import privacy as _privacy

    _channels_ok = _privacy.decide("channels").allowed
    if not _channels_ok:
        logger.info("Private/Offline mode: chat channels (Telegram, Twitch, X) are not started")
    if bool(getattr(config, "allow_telegram_bot", False)) and _channels_ok:
        try:
            from telegram_bot import TelegramBotManager, set_telegram_bot
            tg_agent = get_agent()
            tg_bot = TelegramBotManager(agent=tg_agent)
            set_telegram_bot(tg_bot)
            tg_bot.start()
            logger.info("Telegram bot startup initiated")
        except Exception as e:
            logger.warning(f"Failed to start Telegram bot: {e}")
    
    # --- Twitch Bot startup (v6.7.0) ---
    if bool(getattr(config, "allow_twitch", False)) and _channels_ok:
        try:
            from twitch_bot import get_twitch_bot
            twitch = get_twitch_bot()
            twitch.set_agent(get_agent())
            await twitch.start()
            logger.info("Twitch bot startup initiated")
        except Exception as e:
            logger.warning(f"Failed to start Twitch bot: {e}")

    # --- Twitter/X Bot startup (v6.7.0) ---
    if bool(getattr(config, "allow_twitter", False)) and _channels_ok:
        try:
            from twitter_bot import get_twitter_bot
            twitter = get_twitter_bot()
            twitter.set_agent(get_agent())
            await twitter.start()
            logger.info("Twitter/X bot startup initiated")
        except Exception as e:
            logger.warning(f"Failed to start Twitter/X bot: {e}")

    # --- Routine Scheduler startup ---
    try:
        from agent.routines import get_routine_manager

        from agent.lean.automations import routine_runner

        # Routines run on the lean loop and post into their own chat.
        _routine_callback = routine_runner(get_agent)

        rm = get_routine_manager()
        rm.set_run_callback(_routine_callback)
        rm.start_scheduler()
        logger.info("Routine scheduler started")
    except Exception as exc:
        logger.warning(f"Failed to start routine scheduler: {exc}")

    # Warn if A2A is enabled without authentication
    if getattr(config, "a2a_enabled", False) and not getattr(config, "a2a_auth_key", ""):
        logger.warning("⚠️ A2A protocol enabled WITHOUT authentication key! Set A2A_AUTH_KEY for production.")

    # --- Spotify Playback Monitor startup ---
    if bool(getattr(config, "allow_spotify", False)):
        gateway.start_spotify_monitor()
        logger.info("Spotify playback monitor started")

    async def prune_research():
        from agent.research_notebook import ResearchNotebook
        while True:
            try:
                await asyncio.to_thread(lambda: ResearchNotebook().prune())
                await asyncio.to_thread(get_query_journal().cleanup)
            except Exception:
                logger.warning("Research retention cleanup failed; will retry")
            try:
                from agent.lean.observations import cleanup as cleanup_observations
                await asyncio.to_thread(cleanup_observations)
            except Exception:
                logger.warning("Screenshot retention cleanup failed; will retry")
            try:
                from agent.lean.tool_outputs import cleanup as cleanup_outputs
                await asyncio.to_thread(cleanup_outputs)
            except Exception:
                logger.warning("Saved tool output cleanup failed; will retry")
            try:
                from agent.lean.tracing import cleanup as cleanup_traces
                await asyncio.to_thread(cleanup_traces)
            except Exception:
                logger.warning("Trace cleanup failed; will retry")
            await asyncio.sleep(3600)

    async def learning_worker():
        # Reflections on finished work (agent/learning/reflector.py). Each tick skips
        # while a chat is running, so the model is never shared with a reply.
        from agent.learning import worker_tick
        await asyncio.sleep(90)
        while True:
            await asyncio.to_thread(worker_tick)
            await asyncio.sleep(120)

    async def close_turns():
        # uvicorn waits for open streams before the shutdown code below, so the turns are ended from here.
        from agent.lean import stop
        while not stream_shutdown.SHUTTING_DOWN.is_set():
            await asyncio.sleep(0.2)
        if not await asyncio.to_thread(stop.close_turns, TURN_SAVE_SECONDS):
            logger.warning("A turn was still running when the time to save it ran out")
        stream_shutdown.TURNS_CLOSED.set()

    research_cleanup = asyncio.create_task(prune_research())
    turn_closer = asyncio.create_task(close_turns())
    learning_task = asyncio.create_task(learning_worker())
    _publish_endpoint()
    threading.Thread(target=_endpoint_watch, args=(_ENDPOINT_WATCH_STOP,), name="endpoint-watch", daemon=True).start()
    try:
        yield
    finally:
        if stream_shutdown.SHUTTING_DOWN.is_set():
            await turn_closer
        _ENDPOINT_WATCH_STOP.set()
        _unpublish_endpoint()
        from agent.code_sessions import stop_all as stop_code_runtimes
        await asyncio.to_thread(stop_code_runtimes, "Backend shutdown")
        for task in (turn_closer, research_cleanup, learning_task):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    try:
        from agent.lean.terminal import stop_all_processes

        stop_all_processes()
    except Exception:
        pass
    
    # Shutdown heartbeat scheduler
    try:
        from agent.heartbeat import get_heartbeat_manager
        hb = get_heartbeat_manager()
        if hb:
            hb.stop()
    except Exception:
        pass

    # Shutdown Telegram bot
    try:
        from telegram_bot import get_telegram_bot
        tg = get_telegram_bot()
        if tg:
            tg.stop()
    except Exception:
        pass

    # Shutdown Twitch bot
    try:
        from twitch_bot import get_twitch_bot
        twitch = get_twitch_bot()
        if twitch and twitch.is_running:
            await twitch.stop()
    except Exception:
        pass

    # Shutdown Twitter/X bot
    try:
        from twitter_bot import get_twitter_bot
        twitter = get_twitter_bot()
        if twitter and twitter.is_running:
            await twitter.stop()
    except Exception:
        pass

    # Shutdown routine scheduler
    try:
        from agent.routines import get_routine_manager
        get_routine_manager().stop_scheduler()
    except Exception:
        pass

    await gateway.stop_spotify_monitor()

    # Shutdown Discord bot
    try:
        from discord_bot import get_bot, stop_discord_bot

        if get_bot() is not None:
            await stop_discord_bot()
    except Exception:
        pass
    forget_discord_runtime()
    gateway.attach_loop(None)
    
    logger.info("Shutting down Echo Speak API server...")


app = FastAPI(
    title="Echo Speak API",
    description="Voice AI Assistant API with support for local models",
    version=APP_VERSION,
    lifespan=lifespan
)


from api.routes import creations, onboarding, live_voice, privacy as privacy_routes, project_workspace, echo_code, workbench, companion

for _routes in (system, chat, sessions, projects, memory, settings, capabilities, channels, gateway, lean, learning, media, media_runtime, creations, onboarding, live_voice, privacy_routes, project_workspace, echo_code, workbench, companion):
    app.include_router(_routes.router)
# Ensure domain ToolRegistry entries load independently of agent import order.
for _domain_module in ("agent.voice_runtime", "agent.generation_runtime"):
    try:
        __import__(_domain_module)
    except Exception:
        pass

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(CredentialBrokerError)
async def credential_store_unavailable(request: Request, exc: CredentialBrokerError):
    """A key that can't be saved or read (a locked or missing keyring) says why, instead of a bare 500."""
    logger.warning("Credential store unavailable for {}: {}", request.url.path, exc)
    return JSONResponse({"detail": str(exc)}, status_code=503)


@app.exception_handler(SettingsNotInUse)
async def settings_saved_but_not_in_use(request: Request, exc: SettingsNotInUse):
    logger.warning("{} {}: {}", request.method, request.url.path, exc)
    return JSONResponse({"detail": str(exc), "saved": True}, status_code=503)


@app.middleware("http")
async def local_request_guard_middleware(request: Request, call_next):
    client_ip = request.client.host if request.client else ""
    problem = _local_request_guard(
        request.method, request.headers.get("host", ""), request.headers.get("origin", ""), client_ip
    )
    if problem:
        logger.warning("Refused request to {}: {} (client {})", request.url.path, problem, client_ip)
        return JSONResponse({"detail": f"Request refused: {problem}."}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def api_auth_middleware(request: Request, call_next):
    """Optional shared-key auth for network/remote EchoSpeak access."""
    if request.method.upper() == "OPTIONS" or request.url.path in _PUBLIC_AUTH_PATHS:
        return await call_next(request)
    if request.method.upper() == "GET":
        # Artifact frames load in an <iframe>, which can't send the auth header;
        # a short-lived token from an authenticated call opens that one frame.
        frame = re.fullmatch(r"/lean/artifacts/([a-f0-9]{12})/frame", request.url.path)
        if frame:
            from agent.lean.artifacts import frame_token_ok

            if frame_token_ok(frame.group(1), request.query_params.get("t", "")):
                return await call_next(request)
        # MCP App views (agent/mcp_apps.py) load the same way.
        app_frame = re.fullmatch(r"/lean/mcp-apps/(app-[a-f0-9]{24})/frame", request.url.path)
        if app_frame:
            from agent.mcp_apps import token_ok

            if token_ok(app_frame.group(1), request.query_params.get("t", "")):
                return await call_next(request)
    client_ip = _get_client_ip(request)
    if not _api_auth_ok(request.headers, client_ip):
        wrong = _extract_api_auth_key_from_headers(request.headers)
        return JSONResponse({"detail": "This EchoSpeak key isn't right. Check the key saved on this device." if wrong
                             else "EchoSpeak API auth required."}, status_code=401)
    return await call_next(request)

# Graceful restart support
_restart_requested = False
_restart_lock = threading.Lock()

# Rate limiting
# Interactive desktop use + hydration + dense live harnesses need more headroom
# than 100/min when every poll, state refresh, and mutation shares one IP.
_rate_limit_lock = threading.Lock()
_rate_limits: dict[str, list[float]] = defaultdict(list)
RATE_LIMIT_REQUESTS = int(os.getenv("ECHOSPEAK_RATE_LIMIT_REQUESTS", "240") or 240)
RATE_LIMIT_WINDOW = float(os.getenv("ECHOSPEAK_RATE_LIMIT_WINDOW", "60") or 60.0)
# Safe reads / hydration / diagnostics do not consume the mutation budget.
# Mutations and expensive model routes still count.
_RATE_LIMIT_SAFE_GET_PREFIXES = (
    "/threads",
    "/executions",
    "/traces",
    "/provider",
    "/settings",
    "/memory",
    "/projects",
    "/history",
    "/soul",
    "/sessions/overview",
    "/app/facts",
)


# What the app asks for again and again by itself, some of it several times a second. Each answer comes from memory
# or a small local file. Work that runs commands or a model (git views, searches, /query) is not listed.
_APP_POLLS = re.compile(
    r"/media-runtime/voice/(?:speak/state|setup|drama3|kokoro/setup)"
    r"|/lean/(?:stop-status|work|approvals|agents|task-list|notifications|status)"
    r"|/companion/presentation|/privacy/status|/startup/readiness|/avatar/config|/embeddings/local/status"
    r"|/onboarding(?:/look|/extras|/local-models/jobs/[^/]+)"
    r"|/creations(?:/jobs/[^/]+|/local/setup|/assets/[^/]+/content)?|/media/assets/[^/]+/content"
    r"|/echo-code/external-sessions/[^/]+|/workbench/[^/]+/activity"
)
# Stopping something, or answering an agent that waits for the owner.
_OWNER_CONTROL = re.compile(
    r"/(?:cancel|stop|stop-all|stop-servers|approve|reject|dismiss)$|/approvals/[^/]+$"
    r"|^/lean/(?:work|agent-proposals)/[^/]+$"
)


def _owner_never_waits(request: Request, client_ip: str) -> bool:
    """The owner's Stop, cancel and approval answers are never refused, and the app's own polling doesn't use up the
    limit meant for real requests. Only for a caller the API accepts, on this computer or with the key: anyone else is
    counted on every route. A caller that keeps sending wrong keys is counted too, so these routes can't tell a
    guesser when a key is right."""
    path, method = request.url.path, request.method.upper()
    if method == "OPTIONS":
        return True  # a browser's own question before a request: it carries no key and runs nothing
    wrong_keys = f"wrong key from {client_ip}"
    if not _api_auth_ok(request.headers, client_ip):
        # Public paths (another agent calling /a2a) carry their own keys, which aren't guesses at this one.
        if path not in _PUBLIC_AUTH_PATHS and _extract_api_auth_key_from_headers(request.headers):
            _check_rate_limit(wrong_keys)
        return False
    polled = _APP_POLLS.fullmatch(path) if method == "GET" else method == "POST" and path == "/lean/notifications/claim"
    if not polled and not (method == "POST" and _OWNER_CONTROL.search(path)):
        return False
    with _rate_limit_lock:
        recent = [t for t in _rate_limits.get(wrong_keys, ()) if time.time() - t < RATE_LIMIT_WINDOW]
    return len(recent) < RATE_LIMIT_REQUESTS


def _rate_limit_exempt(path: str, method: str) -> bool:
    """Return True only for inexpensive, read-only, non-model routes.

    Never exempt:
    - POST/PUT/PATCH/DELETE (mutations, model calls, workers)
    - /query
    - rebuild/compact endpoints
    """
    p = str(path or "")
    m = str(method or "GET").upper()
    if p in {"/health", "/metrics", "/favicon.ico"} or p.startswith("/gateway/"):
        return True
    if m != "GET":
        return False
    if p.startswith("/query") or "/confirm" in p or p.endswith("/rebuild-index") or p.endswith("/compact"):
        return False
    if any(p == pref.rstrip("/") or p.startswith(pref) for pref in _RATE_LIMIT_SAFE_GET_PREFIXES):
        return True
    return False


_rate_limits_swept = 0.0


def _check_rate_limit(client_ip: str) -> tuple[bool, int]:
    """Check if client is within rate limit. Returns (allowed, remaining)."""
    global _rate_limits_swept
    now = time.time()
    with _rate_limit_lock:
        if now - _rate_limits_swept >= RATE_LIMIT_WINDOW:  # callers that are gone don't stay in memory
            _rate_limits_swept = now
            for gone in [k for k, times in _rate_limits.items() if not times or now - times[-1] >= RATE_LIMIT_WINDOW]:
                del _rate_limits[gone]
        # Clean old entries
        _rate_limits[client_ip] = [
            t for t in _rate_limits[client_ip] if now - t < RATE_LIMIT_WINDOW
        ]
        current_count = len(_rate_limits[client_ip])
        if current_count >= RATE_LIMIT_REQUESTS:
            return False, 0
        _rate_limits[client_ip].append(now)
        return True, RATE_LIMIT_REQUESTS - current_count - 1


# Addresses that signed in, with the key they used, most recent last. Only a right key adds one.
_signed_in: OrderedDict[str, str] = OrderedDict()
# The different wrong keys each address sent in the last window (their hash, and when each came first), latest last.
_wrong_keys: OrderedDict[str, dict[int, float]] = OrderedDict()
FAILED_SIGN_INS = 20
SIGN_IN_ADDRESSES = 1024


def _sign_in_network(address: str) -> str:
    """One IPv6 customer or home has a whole /64 to pick addresses from, so it counts as one address."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    return address if ip.version == 4 else str(ipaddress.ip_network((int(ip) >> 64 << 64, 64)))


def _sign_in_wait(headers: Any, address: str) -> int:
    """How many seconds a request that carries a key has to wait, 0 if it may go on.

    An address may try FAILED_SIGN_INS different wrong keys in a window; after that every sign-in from it waits,
    whatever its key. The same wrong key again is no new try: a device that polls with an old key works as soon as the
    key is corrected. This computer, and an address that signed in with the current key before, never wait with the
    right key. Requests with a wrong key are limited everywhere, in a count of their own."""
    provided = _extract_api_auth_key_from_headers(headers)
    if not provided or not _api_auth_required_for_host(address):
        return 0
    right, local, key = _api_auth_ok(headers, address), _is_local_client(address), _configured_api_auth_key()
    network, now, tries = _sign_in_network(address), time.time(), min(FAILED_SIGN_INS, RATE_LIMIT_REQUESTS)

    def left(since: float) -> int:
        return max(1, math.ceil(since + RATE_LIMIT_WINDOW - now))

    with _rate_limit_lock:
        # The latest is last, in each address and among them, so only what has run out is looked at.
        while _wrong_keys and now - next(reversed(next(iter(_wrong_keys.values())).values())) >= RATE_LIMIT_WINDOW:
            _wrong_keys.popitem(last=False)
        seen = {k: t for k, t in _wrong_keys.get(network, {}).items() if now - t < RATE_LIMIT_WINDOW}
        room = network in _wrong_keys or len(_wrong_keys) < SIGN_IN_ADDRESSES
        if not local and _signed_in.get(address) != key:
            if len(seen) >= tries:
                return left(list(seen.values())[-tries])
            if not room:  # nobody's count is dropped to make room: a new address waits instead
                return left(next(reversed(next(iter(_wrong_keys.values())).values())))
        if right:
            if not local:
                _signed_in[address] = key
                _signed_in.move_to_end(address)
                while len(_signed_in) > SIGN_IN_ADDRESSES:
                    _signed_in.popitem(last=False)
            return 0
        if not local and room and len(seen) < tries and hash(provided) not in seen:
            _wrong_keys[network] = {**seen, hash(provided): now}
            _wrong_keys.move_to_end(network)
    bucket = f"failed sign-in {network}"
    if _check_rate_limit(bucket)[0]:
        return 0
    with _rate_limit_lock:
        return left((_rate_limits.get(bucket) or [now])[0])


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    """Rate limit requests per client IP.

    Safe GET hydration paths are exempt so a completed mutation is never
    misreported as failed solely because a follow-up state read was limited.
    Mutations still count and must not be blindly retried by clients, except
    the owner's own Stop, cancel and approval answers (_owner_never_waits).
    """
    path = request.url.path
    method = request.method
    if method.upper() != "OPTIONS" and path not in _PUBLIC_AUTH_PATHS:
        address = _get_client_ip(request)
        if wait := _sign_in_wait(request.headers, address):
            return JSONResponse(
                {"detail": f"Too many failed sign-ins from this address. Try again in {wait} second{'s' if wait > 1 else ''}.",
                 "code": "rate_limited"},
                status_code=429, headers={"Retry-After": str(wait), "X-RateLimit-Remaining": "0"})
        if _extract_api_auth_key_from_headers(request.headers) and not _api_auth_ok(request.headers, address):
            if not _rate_limit_exempt(path, method):
                _check_rate_limit(f"wrong key from {address}")  # what _owner_never_waits looks at
            return await call_next(request)  # refused by api_auth_middleware
    if _rate_limit_exempt(path, method):
        response = await call_next(request)
        response.headers["X-RateLimit-Policy"] = "safe-get-exempt"
        return response

    client_ip = _get_client_ip(request)
    if _owner_never_waits(request, client_ip):
        return await call_next(request)
    allowed, remaining = _check_rate_limit(client_ip)

    if not allowed:
        retry_after = max(1, int(RATE_LIMIT_WINDOW))
        return Response(
            content='{"detail":"Rate limit exceeded. Try again later.","code":"rate_limited"}',
            status_code=429,
            media_type="application/json",
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Remaining": "0",
            },
        )

    response = await call_next(request)
    response.headers["X-RateLimit-Remaining"] = str(remaining)
    return response


@app.middleware("http")
async def check_graceful_restart(request: Request, call_next):
    """Middleware to handle graceful restart after request completes."""
    global _restart_requested
    response = await call_next(request)
    
    with _restart_lock:
        if _restart_requested:
            logger.info("Graceful restart requested - exiting after response")
            # Use os._exit for immediate termination
            # External process manager (systemd, docker, uvicorn --reload) will restart
            # Small delay to ensure response is sent
            def _do_exit():
                time.sleep(0.5)
                logger.info("Exiting for restart...")
                os._exit(0)
            threading.Thread(target=_do_exit, daemon=True).start()
    
    return response


class RestartRequest(BaseModel):
    """Request model for restart endpoint."""
    delay_seconds: int = Field(default=1, description="Seconds to wait before restart")


class RestartResponse(BaseModel):
    """Response model for restart endpoint."""
    message: str
    restart_scheduled: bool


def _get_admin_api_key() -> str:
    """Get admin API key from environment or generate one."""
    key = os.getenv("ADMIN_API_KEY", "").strip()
    if not key:
        # Generate a random key if not set
        import secrets
        key = secrets.token_hex(16)
        logger.warning("ADMIN_API_KEY not set. A random key has been generated. Set ADMIN_API_KEY in .env for production.")
        logger.debug(f"Generated admin key: {key}")
    return key


_ADMIN_API_KEY = None


def _verify_admin_key(api_key: str = Header(None, alias="X-Admin-Key")) -> str:
    """Dependency to verify admin API key."""
    global _ADMIN_API_KEY
    if _ADMIN_API_KEY is None:
        _ADMIN_API_KEY = _get_admin_api_key()
    
    if not api_key or not hmac.compare_digest(str(api_key).encode("utf-8"), str(_ADMIN_API_KEY).encode("utf-8")):
        raise HTTPException(
            status_code=403,
            detail="Admin access required. Provide X-Admin-Key header."
        )
    return api_key


@app.post("/admin/restart", response_model=RestartResponse)
async def request_restart(
    req: RestartRequest = RestartRequest(),
    _: str = Depends(_verify_admin_key)
):
    """Schedule a graceful restart after current request completes.
    
    Requires X-Admin-Key header with ADMIN_API_KEY from environment.
    The server will exit after completing the current response,
    and an external process manager (systemd, docker, uvicorn) will restart it.
    """
    global _restart_requested
    
    with _restart_lock:
        if _restart_requested:
            return RestartResponse(message="Restart already scheduled", restart_scheduled=True)
        _restart_requested = True
    
    logger.info(f"Restart scheduled in {req.delay_seconds}s")
    return RestartResponse(
        message=f"Restart scheduled. Server will restart after current request completes.",
        restart_scheduled=True
    )


def start_server(host: str = None, port: int = None):
    """
    Start the FastAPI server.

    Args:
        host: Host to bind to.
        port: Port to listen on.
    """
    import uvicorn
    host = host or config.api.host
    port = port or config.api.port
    import ipaddress
    normalized_host = str(host or "").strip().strip("[]").lower()
    try:
        loopback = normalized_host == "localhost" or ipaddress.ip_address(normalized_host).is_loopback
    except ValueError:
        loopback = False
    auth_ready = bool(
        getattr(config, "api_auth_enabled", False)
        and str(getattr(config, "api_auth_key", "") or "").strip()
    )
    if not loopback and not auth_ready:
        raise RuntimeError(
            f"Refusing unauthenticated non-loopback API bind to {host}. "
            "Enable API_AUTH_ENABLED and set API_AUTH_KEY, or bind to 127.0.0.1/::1."
            )
    global _SERVE_ADDRESS
    _SERVE_ADDRESS = (str(host), int(port))
    logger.info(f"Starting server on {host}:{port}")
    stream_shutdown.install()  # endless event streams must not keep a stopping server alive
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=GRACEFUL_SECONDS)


if __name__ == "__main__":
    start_server()
