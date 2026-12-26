import asyncio
import json
import os
import re
import secrets
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, field_validator
from starlette.datastructures import Headers

from . import catalog, gemini, groups, protocol, store, trust
from . import commerce as shop
from .catalog import Filters, Model, Profile, Quantity, RuleError

WEB = Path(__file__).resolve().parents[1] / "web"
RESULTS = Path(__file__).resolve().parents[1] / "results"
PUBLIC = {"/api/guest", "/api/signup", "/api/login", "/api/eval/token", "/api/health", "/api/status", "/api/eval/results"}
MAX_REQUEST_BYTES = 65536
MAX_RATE_KEYS = 2000
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
HOST_PORT_RE = re.compile(r"^(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.\-]+)(?::(\d{1,5}))?$")
CORS_METHODS = "GET, POST, PUT, DELETE, OPTIONS"
CORS_HEADERS = "Authorization, Content-Type, Accept, MCP-Protocol-Version, Mcp-Session-Id, X-Eval-Key"
hits = defaultdict(deque)
password_slots = asyncio.Semaphore(2)


def _extra_origins() -> set[str]:
    return {o.strip() for o in os.getenv("EXTRA_ORIGINS", "").split(",") if o.strip()}


def _extra_hosts() -> list[str]:
    return [h.strip() for h in os.getenv("EXTRA_HOSTS", "").split(",") if h.strip()]


def _is_trusted_host(host: str) -> bool:
    if not host:
        return False
    match = HOST_PORT_RE.fullmatch(host)
    if not match:
        return False
    hostname, port = match.group(1).lower(), match.group(2)
    if port is not None and not (1 <= int(port) <= 65535):
        return False
    if hostname in LOOPBACK_HOSTS:
        return True
    for entry in _extra_hosts():
        if entry.endswith(":*"):
            if hostname == entry[:-2].lower():
                return True
        elif host.lower() == entry.lower():
            return True
    return False


def _rate_limit_for(path: str) -> int | None:
    if path in ("/api/guest", "/api/signup", "/api/login"):
        return 20
    if path.startswith("/api/group/"):
        return 90
    if path == "/api/eval/token":
        return 150
    if path == "/api/chat":
        return 600
    if path.startswith("/mcp"):
        return 1200
    return None


def _user_rate_limit_for(path: str) -> int | None:
    if path == "/api/chat":
        return 60
    if path.startswith("/mcp"):
        return 180
    return None


def _error_body(code: str, message: str) -> dict:
    return {"detail": message, "error": {"code": code, "message": message}}


def _check_rate_limit(client_ip: str, path: str, limit: int) -> bool:
    now = time.monotonic()
    if len(hits) > MAX_RATE_KEYS:
        stale = [k for k, q in hits.items() if not q or q[-1] < now - 60]
        for k in stale:
            hits.pop(k, None)
        if len(hits) > MAX_RATE_KEYS:
            return False
    bucket_key = (client_ip, path)
    bucket = hits[bucket_key]
    while bucket and bucket[0] < now - 60:
        bucket.popleft()
    if len(bucket) >= limit:
        return False
    bucket.append(now)
    return True


class Boundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        extra_origins = _extra_origins()
        origin = headers.get("origin")
        cors_allowed = bool(origin and origin in extra_origins)

        async def reject(code, error_code, message):
            extra = {"WWW-Authenticate": "Bearer"} if code == 401 else {}
            if cors_allowed:
                extra["Access-Control-Allow-Origin"] = origin
                extra["Vary"] = "Origin"
            return await JSONResponse(_error_body(error_code, message), code, headers=extra)(scope, receive, send)

        async def secure(event):
            if event["type"] == "http.response.start":
                hdrs = [
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"content-security-policy", b"default-src 'self'; object-src 'none'; "
                     b"base-uri 'none'; frame-ancestors 'none'; form-action 'self'"),
                ]
                if cors_allowed:
                    hdrs.extend([
                        (b"access-control-allow-origin", origin.encode("latin-1")),
                        (b"vary", b"Origin"),
                    ])
                event["headers"].extend(hdrs)
            await send(event)

        host = headers.get("host", "")
        if path.startswith(("/api/", "/mcp")):
            if not _is_trusted_host(host):
                return await reject(421, "untrusted_host", "Untrusted host.")
            if origin and not cors_allowed and origin not in ("https://" + host, "http://" + host):
                return await reject(403, "untrusted_origin", "Untrusted origin.")
            if scope.get("method") == "OPTIONS":
                if cors_allowed:
                    resp = Response(
                        status_code=204,
                        headers={
                            "Access-Control-Allow-Origin": origin,
                            "Access-Control-Allow-Methods": CORS_METHODS,
                            "Access-Control-Allow-Headers": CORS_HEADERS,
                            "Access-Control-Max-Age": "600",
                            "Vary": "Origin",
                        },
                    )
                    return await resp(scope, receive, send)
                return await reject(403, "untrusted_origin", "Untrusted origin.")
            length_header = headers.get("content-length")
            if length_header is not None:
                if (not length_header.isdecimal() or len(length_header) > 9
                        or int(length_header) > MAX_REQUEST_BYTES):
                    return await reject(413, "payload_too_large", "Request too large.")
            elif scope.get("method") in ("POST", "PUT", "PATCH"):
                # Guard against chunked requests omitting Content-Length.
                chunks = []
                total = 0
                more_body = True
                while more_body:
                    event = await receive()
                    if event["type"] == "http.disconnect":
                        return
                    body = event.get("body", b"")
                    total += len(body)
                    if total > MAX_REQUEST_BYTES:
                        return await reject(413, "payload_too_large", "Request too large.")
                    chunks.append(body)
                    more_body = event.get("more_body", False)
                buffered = b"".join(chunks)
                sent = False

                async def replay():
                    nonlocal sent
                    if not sent:
                        sent = True
                        return {"type": "http.request", "body": buffered, "more_body": False}
                    return await receive()

                receive = replay
            limit = _rate_limit_for(path)
            if limit is not None:
                client_ip = (scope.get("client") or ("local",))[0]
                if not _check_rate_limit(client_ip, path, limit):
                    return await reject(429, "rate_limited", "Too many requests. Please wait a minute.")
            if path not in PUBLIC:
                scheme, _, token = headers.get("authorization", "").partition(" ")
                uid = store.identify(token) if scheme.lower() == "bearer" and token else None
                if not uid:
                    return await reject(401, "unauthorized", "Sign in again to continue.")
                user_limit = _user_rate_limit_for(path)
                if user_limit is not None and not _check_rate_limit(f"uid:{uid}", path, user_limit):
                    return await reject(429, "rate_limited", "Too many requests. Please wait a minute.")
                scope.setdefault("state", {}).update(uid=uid, token=token)
        await self.app(scope, receive, secure)


@asynccontextmanager
async def lifespan(app):
    store.init()
    async with protocol.mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Commerce", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(Boundary)
app.include_router(groups.router)


@app.exception_handler(RuleError)
async def domain_error(request, error: RuleError):
    return JSONResponse(_error_body(error.code, str(error)), status_code=error.http_status)


class Credentials(Model):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=180)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def lower(cls, value):
        return value.casefold()


class Registration(Credentials):
    profile: Profile


@app.get("/api/health")
def health():
    return {"ok": True, "restaurants": len(catalog.RESTAURANTS), "dishes": len(catalog.DISHES)}


@app.get("/api/status")
def status():
    return {
        "ok": True,
        **gemini.provider_status(),
        "mcp_tools": 8,
        "proof_engine_version": "1.0",
        "restaurants": len(catalog.RESTAURANTS),
        "dishes": len(catalog.DISHES),
    }


@app.get("/api/eval/results")
def eval_results():
    """Return actual saved evaluation artifacts from results/. Never fabricates numbers."""
    specs = [
        ("submission.json", "Local · Submission checks", "latest"),
        ("phase3.json", "Phase 3 · Checkpoint", "historical"),
        ("phase2b.json", "Phase 2B · Trust engine & hardening", "historical"),
        ("baseline-phase2a.json", "Phase 2A · Isolated baseline", "historical"),
        ("latest.json", "Original checkpoint (latest.json)", "historical"),
    ]
    runs = []
    seen = set()
    for fname, label, kind in specs:
        path = RESULTS / fname
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                runs.append({
                    "id": fname.removesuffix(".json"),
                    "file": fname,
                    "label": label,
                    "kind": kind,
                    "summary": data.get("summary", {}),
                    "cases": data.get("cases", []),
                })
                seen.add(fname)
            except (OSError, ValueError):
                continue
    # Include any genuinely measured Gemini eval run if present.
    gemini_runs = []
    if RESULTS.is_dir():
        for filename in ("gemini-phase3.json", "gemini-phase3-v2.json", "gemini-review.json"):
            path = RESULTS / filename
            if not path.is_file():
                continue
            if path.name in seen:
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if len(data.get("cases", [])) != 40 or data.get("summary", {}).get("cases") != 40:
                    continue
                gemini_runs.append({
                    "id": path.stem,
                    "file": path.name,
                    "label": f"Gemini run ({path.name})",
                    "kind": "gemini",
                    "summary": data.get("summary", {}),
                    "cases": data.get("cases", []),
                })
            except (OSError, ValueError):
                continue
    return {
        "runs": runs + gemini_runs,
        "gemini_available": bool(gemini_runs),
        "gemini_note": (
            "Measured Gemini results loaded."
            if gemini_runs
            else "No Gemini evaluation artifact found yet. Configure MODEL_NAME and MODEL_KEY in .env to run a live comparison."
        ),
    }


def _eval_token_enabled() -> bool:
    val = os.getenv("ENABLE_EVAL_TOKEN", "true").strip().lower()
    return val not in {"false", "0", "no", "off"}


def _eval_token_authorized(request: Request) -> JSONResponse | None:
    if not _eval_token_enabled():
        return JSONResponse(
            _error_body("eval_token_disabled", "Evaluation token minting is disabled on this server."),
            status_code=403,
        )
    expected = os.getenv("EVAL_TOKEN_KEY", "").strip()
    if expected:
        provided = request.headers.get("x-eval-key", "").strip()
        if not provided or not secrets.compare_digest(provided.encode(), expected.encode()):
            return JSONResponse(
                _error_body("eval_key_required", "Valid X-Eval-Key header is required."),
                status_code=403,
            )
    return None


@app.post("/api/eval/token")
def eval_token(request: Request, body: Profile):
    denied = _eval_token_authorized(request)
    if denied is not None:
        return denied
    return {"token": store.register(body)}


@app.post("/api/guest")
def guest():
    return {"token": store.register(Profile())}


@app.post("/api/signup")
async def signup(body: Registration):
    async with password_slots:
        return {"token": await asyncio.to_thread(store.register, body.profile, body.email, body.password)}


@app.post("/api/login")
async def login(body: Credentials):
    async with password_slots:
        return {"token": await asyncio.to_thread(store.login, body.email, body.password)}


@app.post("/api/logout")
def logout(request: Request):
    with store.transaction() as db:
        db.execute("DELETE FROM sessions WHERE digest=?", (store.digest(request.state.token),))
    return {"ok": True}


@app.get("/api/profile")
def profile(request: Request):
    with store.transaction(False) as db:
        return store.profile(db, request.state.uid)


@app.put("/api/profile")
def update(request: Request, body: Profile):
    return store.update_profile(request.state.uid, body)


@app.get("/api/restaurants")
def restaurants(request: Request, filters: Annotated[Filters, Query()]):
    return catalog.search(profile(request), filters)


@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(request: Request, restaurant_id: str):
    return catalog.menu(profile(request), restaurant_id)


class Edit(Model):
    dish_id: str
    quantity: Quantity = 1
    mode: Literal["add", "set", "replace"] = "add"
    replace_dish_id: str | None = None
    expected_revision: int | None = None


class Approval(Model):
    confirmation_id: str


@app.get("/api/cart")
def cart(request: Request):
    return shop.view(request.state.uid)


@app.get("/api/cart/proof")
def cart_proof(request: Request):
    with store.transaction(False) as db:
        p = store.profile(db, request.state.uid)
        current = shop.snapshot(db, request.state.uid)
        preview_row = db.execute(
            "SELECT stage, expires FROM previews WHERE uid=?", (request.state.uid,)
        ).fetchone()
    state = store.dialogue(request.state.token)
    policy = state.get("policy", {})
    auth_state = "pending"
    if preview_row and preview_row["expires"] > time.time() and preview_row["stage"] == 2:
        auth_state = "reconfirm_required"
    return trust.verify_cart(p, current, policy=policy, authorization=auth_state)


@app.post("/api/cart")
def edit(request: Request, body: Edit):
    return shop.edit(request.state.uid, **body.model_dump())


@app.post("/api/orders/preview")
def preview(request: Request):
    return shop.preview(request.state.uid)


@app.post("/api/orders")
def place(request: Request, body: Approval):
    return shop.place(request.state.uid, body.confirmation_id)


@app.get("/api/orders")
def orders(request: Request):
    return shop.history(request.state.uid)


@app.get("/api/orders/{order_id}")
def track(request: Request, order_id: str):
    return shop.track(request.state.uid, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel(request: Request, order_id: str):
    return shop.track(request.state.uid, order_id, cancel=True)


def sse(data):
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


STREAM_HEADERS = {"X-Accel-Buffering": "no", "Cache-Control": "no-store"}


@app.get("/api/events")
async def events(request: Request):
    async def watch():
        previous = None
        while store.identify(request.state.token):
            current = cart(request)
            latest = orders(request)
            key = (current.revision, [(o.order_id, o.status) for o in latest])
            if previous != key:
                yield sse({"cart": current.model_dump(), "orders": [o.model_dump() for o in latest]})
                previous = key
            else:
                yield ": heartbeat\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(watch(), media_type="text/event-stream", headers=STREAM_HEADERS)


class Message(Model):
    message: str = Field(min_length=1, max_length=500)


@app.post("/api/chat")
async def chat(request: Request, body: Message):
    from .agent import stream
    async def reply():
        async for event in stream(app, request.state.uid, request.state.token, body.message):
            yield sse(event)
    return StreamingResponse(reply(), media_type="text/event-stream", headers=STREAM_HEADERS)


@app.get("/")
def home():
    return FileResponse(WEB / "index.html")


app.mount("/assets", StaticFiles(directory=WEB))
app.mount("/", protocol.server)
