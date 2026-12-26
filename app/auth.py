"""Dashboard sign-in with OpenID Connect. Built for Microsoft Entra ID; any OIDC provider works.

Every request needs a signed-in user unless it is on the short public list below (deny by default):
the ingest routes, /healthz and /auth/*. API calls without a session get 401; page loads are sent to
the sign-in page. The session is a signed cookie, so nothing is stored on the server.

Environment:
  OIDC_ISSUER          https://login.microsoftonline.com/<tenant-id>/v2.0 (tenant-specific; the
                       multi-tenant /common, /organizations and /consumers issuers are refused)
  OIDC_CLIENT_ID       the app registration's Application (client) ID
  OIDC_CLIENT_SECRET   a client secret of that registration
  SESSION_SECRET       random, at least 32 characters (openssl rand -hex 32). Changing it signs everyone out.
  PUBLIC_BASE_URL      e.g. https://metrics.example.com: builds the redirect URI and is the only origin
                       accepted on POSTs; sign-ins started on any other host are sent there first.
                       Required on Vercel production. On a Vercel preview it defaults to the branch URL
                       (https://$VERCEL_BRANCH_URL); elsewhere, without it, both come from the request's host.
  AUTH_REQUIRED_ROLE   an app role the user must hold (Entra: the "roles" claim). Recommended.
  AUTH_ALLOWED_EMAILS  comma-separated addresses, matched against "email", else "preferred_username"
                       At least one of AUTH_REQUIRED_ROLE / AUTH_ALLOWED_EMAILS must be set.
  SESSION_MAX_HOURS    how long a sign-in lasts (default 12)
  AUTH_DISABLED=1      local development only: no sign-in. Ignored when VERCEL is set.
"""
import html
import logging
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Mapping, Optional
from urllib.parse import quote, urlsplit

import httpx
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, HTTPException, Request
from joserfc.errors import JoseError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

log = logging.getLogger("uvicorn.error")

SESSION_COOKIE = "cm_session"
MULTI_TENANT = {"common", "organizations", "consumers"}
_DEV_SECRET = secrets.token_hex(32)   # sessions when sign-in is off; per process


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    disabled: bool
    issuer: str = ""
    client_id: str = ""
    client_secret: str = ""
    session_secret: str = _DEV_SECRET
    base_url: Optional[str] = None
    required_role: Optional[str] = None
    allowed_emails: FrozenSet[str] = frozenset()
    max_age: int = 12 * 3600

    @property
    def cookie_secure(self) -> bool:
        if self.disabled:
            return False
        return not (self.base_url or "").startswith("http://")


def load_settings(env: Mapping[str, str]) -> Settings:
    if env.get("AUTH_DISABLED", "").lower() in ("1", "true", "yes"):
        if not env.get("VERCEL"):
            return Settings(disabled=True)
        log.warning("AUTH_DISABLED is ignored on Vercel; sign-in stays on.")

    problems = []
    issuer = (env.get("OIDC_ISSUER") or "").rstrip("/")
    if not issuer:
        problems.append("OIDC_ISSUER is not set")
    elif not issuer.startswith("https://"):
        problems.append("OIDC_ISSUER must be an https:// URL")
    elif MULTI_TENANT & set(urlsplit(issuer).path.lower().split("/")):
        problems.append("OIDC_ISSUER must be your tenant's issuer "
                        "(https://login.microsoftonline.com/<tenant-id>/v2.0), not a multi-tenant one")
    for name in ("OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET"):
        if not env.get(name):
            problems.append(f"{name} is not set")
    session_secret = env.get("SESSION_SECRET") or ""
    if len(session_secret) < 32:
        problems.append("SESSION_SECRET must be at least 32 characters (openssl rand -hex 32)")
    role = (env.get("AUTH_REQUIRED_ROLE") or "").strip() or None
    emails = frozenset(e.strip().lower() for e in (env.get("AUTH_ALLOWED_EMAILS") or "").split(",") if e.strip())
    if not role and not emails:
        problems.append("set AUTH_REQUIRED_ROLE or AUTH_ALLOWED_EMAILS, or nobody can be let in")
    base_url = (env.get("PUBLIC_BASE_URL") or "").rstrip("/") or None
    vercel_env = env.get("VERCEL_ENV")
    if not base_url and vercel_env == "preview" and env.get("VERCEL_BRANCH_URL"):
        # Previews get a new URL per deployment, but the branch URL stays put: it's the one to register.
        base_url = "https://" + env["VERCEL_BRANCH_URL"].strip().rstrip("/")
    if not base_url and vercel_env == "production":
        problems.append("PUBLIC_BASE_URL must be set in production (e.g. https://metrics.example.com)")
    if base_url:
        parts = urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path or parts.query:
            problems.append("PUBLIC_BASE_URL must be a scheme and host only, e.g. https://metrics.example.com")
    try:
        hours = float(env.get("SESSION_MAX_HOURS", "12"))
        if hours <= 0:
            raise ValueError
    except ValueError:
        problems.append("SESSION_MAX_HOURS must be a positive number")
        hours = 12
    if problems:
        raise ConfigError("sign-in is misconfigured: " + "; ".join(problems))
    return Settings(disabled=False, issuer=issuer, client_id=env["OIDC_CLIENT_ID"],
                    client_secret=env["OIDC_CLIENT_SECRET"], session_secret=session_secret,
                    base_url=base_url, required_role=role, allowed_emails=emails, max_age=int(hours * 3600))


def settings() -> Settings:
    return load_settings(os.environ)


# ---- Who is signed in --------------------------------------------------------------


def _login_name(claims: Mapping[str, Any]) -> str:
    return str(claims.get("email") or claims.get("preferred_username") or "")


def is_allowed(s: Settings, user: Mapping[str, Any]) -> bool:
    """user is the session's record (login, roles), built from the ID token at sign-in."""
    if s.required_role and s.required_role not in (user.get("roles") or []):
        return False
    if s.allowed_emails and str(user.get("login") or "").lower() not in s.allowed_emails:
        return False
    return True


def current_user(request: Request, s: Settings) -> Optional[Dict[str, Any]]:
    """The session's user, if the sign-in is still fresh and still allowed under today's settings."""
    if s.disabled:
        return {"name": "Local development", "login": "", "auth": False}
    user, at = request.session.get("user"), request.session.get("login_at")
    if not isinstance(user, dict) or not isinstance(at, int) or time.time() - at > s.max_age:
        return None
    return user if is_allowed(s, user) else None


def same_origin(request: Request, s: Settings) -> bool:
    """CSRF check for POSTs: the browser's Origin (or Referer) must be this site."""
    origin = request.headers.get("origin")
    if not origin and request.headers.get("referer"):
        ref = urlsplit(request.headers["referer"])
        origin = f"{ref.scheme}://{ref.netloc}"
    expected = s.base_url or f"{request.url.scheme}://{request.url.netloc}"
    return bool(origin) and origin.rstrip("/").lower() == expected.lower()


def require_same_origin(request: Request) -> None:
    """FastAPI dependency for every state-changing route that a browser session can call."""
    if not same_origin(request, settings()):
        raise HTTPException(403, "Cross-site request refused")


# ---- Middleware --------------------------------------------------------------------

# (method, path) pairs anyone may call, and path prefixes open to every method. The ingest routes
# check their own credential (the token in the path, the upload key), or are off (open /metrics);
# the scheduled jobs check CRON_SECRET.
PUBLIC_ROUTES = {("GET", "/healthz"), ("HEAD", "/healthz"),
                 ("PUT", "/metrics"), ("POST", "/metrics"), ("POST", "/upload"),
                 ("POST", "/internal/jobs/retention")}
PUBLIC_PREFIXES = ("/auth/",)
INGEST_PREFIX, INGEST_METHODS = "/ingest/", ("PUT", "POST")
PAGE_PREFIXES = ("/dashboard", "/docs", "/redoc")   # browsers get sent to sign in; the rest get 401


def is_public(method: str, path: str) -> bool:
    return ((method, path) in PUBLIC_ROUTES or path.startswith(PUBLIC_PREFIXES)
            or (method in INGEST_METHODS and path.startswith(INGEST_PREFIX)))


async def gate(request: Request, call_next):
    if is_public(request.method, request.url.path):
        return await call_next(request)
    try:
        s = settings()
    except ConfigError as e:
        log.error("%s", e)
        return JSONResponse({"detail": "Sign-in isn't configured on this server. See its logs."}, status_code=500)
    if current_user(request, s) is not None:
        return await call_next(request)
    path = request.url.path
    if request.method in ("GET", "HEAD") and (path == "/" or path.startswith(PAGE_PREFIXES)):
        target = path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse("/auth/login?next=" + quote(target, safe=""), status_code=302)
    return JSONResponse({"detail": "Sign in required"}, status_code=401)


class LazySessionMiddleware:
    """Starlette's signed-cookie sessions, with the secret read from the environment when a request
    arrives (so tests and a changed SESSION_SECRET take effect without re-importing the app). When
    sign-in is misconfigured, requests go through without a session: ingest keeps working, and the
    gate answers everything else with 500."""

    def __init__(self, app):
        self.app = app
        self._inner = None
        self._key = None

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        try:
            s = settings()
        except ConfigError:
            return await self.app(scope, receive, send)
        key = (s.session_secret, s.cookie_secure, s.max_age)
        if self._inner is None or self._key != key:
            self._inner = SessionMiddleware(self.app, secret_key=s.session_secret, session_cookie=SESSION_COOKIE,
                                            max_age=s.max_age, same_site="lax", https_only=s.cookie_secure)
            self._key = key
        await self._inner(scope, receive, send)


def install(app) -> None:
    """Add the gate inside the session middleware (the last one added runs first)."""
    app.middleware("http")(gate)
    app.add_middleware(LazySessionMiddleware)
    app.include_router(router)


# ---- Routes ------------------------------------------------------------------------

router = APIRouter(prefix="/auth", include_in_schema=False)
_clients: Dict[tuple, Any] = {}


def oidc_client(s: Settings):
    key = (s.issuer, s.client_id, s.client_secret)
    if key not in _clients:
        _clients[key] = OAuth().register(
            name="oidc",
            client_id=s.client_id,
            client_secret=s.client_secret,
            server_metadata_url=s.issuer + "/.well-known/openid-configuration",
            client_kwargs={"scope": "openid profile email", "code_challenge_method": "S256"},
        )
    return _clients[key]


def _safe_next(value: Optional[str]) -> str:
    """Only paths on this site: no //host, no scheme, no backslashes or control characters."""
    if (not value or not value.startswith("/") or value.startswith("//") or "\\" in value
            or any(ord(c) < 32 for c in value)):
        return "/dashboard/"
    return value


def _page(title: str, body: str, status: int) -> HTMLResponse:
    return HTMLResponse(
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<meta name=\"color-scheme\" content=\"light dark\">"
        f"<title>{html.escape(title)} · Content Cache Metrics</title></head>"
        f"<body><main><h1>{html.escape(title)}</h1>{body}</main></body></html>",
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def _settings_or_page():
    try:
        return settings(), None
    except ConfigError as e:
        log.error("%s", e)
        return None, _page("Sign-in isn't configured", "<p>See the server's logs.</p>", 500)


def _redirect_uri(request: Request, s: Settings) -> str:
    base = s.base_url or f"{request.url.scheme}://{request.url.netloc}"
    return base + "/auth/callback"


@router.get("/login")
async def login(request: Request, next: Optional[str] = None):
    s, err = _settings_or_page()
    if err:
        return err
    target = _safe_next(next)
    if s.disabled:
        return RedirectResponse(target, status_code=302)
    if s.base_url and request.url.netloc.lower() != urlsplit(s.base_url).netloc.lower():
        # Start on the public host: the sign-in state is kept in a cookie for this host, and the
        # identity provider sends the browser back to the public host's callback. Hosts only, so a
        # proxy that reports http for an https request can't cause a redirect loop.
        return RedirectResponse(f"{s.base_url}/auth/login?next={quote(target, safe='')}", status_code=302)
    request.session["auth_next"] = target
    try:
        return await oidc_client(s).authorize_redirect(request, _redirect_uri(request, s))
    except httpx.HTTPError as e:
        return _unreachable(s, e)


def _unreachable(s: Settings, e: Exception) -> HTMLResponse:
    log.error("identity provider unreachable (%s): %r", s.issuer, e)
    return _page("Can't reach the identity provider",
                 "<p>Check OIDC_ISSUER and the network, then try again.</p>"
                 '<p><a href="/auth/login">Try again</a></p>', 502)


@router.get("/callback")
async def callback(request: Request):
    s, err = _settings_or_page()
    if err:
        return err
    if s.disabled:
        return RedirectResponse("/dashboard/", status_code=302)
    retry = '<p><a href="/auth/login">Try again</a></p>'
    if request.query_params.get("error"):
        detail = request.query_params.get("error_description") or request.query_params["error"]
        log.warning("sign-in refused by the identity provider: %s", detail)
        return _page("Sign-in didn't finish", f"<p>{html.escape(detail)}</p>{retry}", 403)
    target = _safe_next(request.session.get("auth_next"))
    try:
        token = await oidc_client(s).authorize_access_token(request)
    except OAuthError as e:          # state mismatch, or the token endpoint refused the code
        reason = e.description or e.error or "Unknown error"
    except JoseError as e:           # the ID token: signature, issuer, audience, nonce, expiry
        reason = f"The identity provider's token didn't verify ({e.error})."
    except httpx.HTTPError as e:
        return _unreachable(s, e)
    else:
        reason = None
    if reason:
        log.warning("sign-in failed: %s", reason)
        request.session.clear()
        return _page("Sign-in failed", f"<p>{html.escape(reason)}</p>{retry}", 400)
    claims = token.get("userinfo") or {}
    user = {
        "name": str(claims.get("name") or _login_name(claims) or claims.get("sub") or ""),
        "login": _login_name(claims),
        "sub": claims.get("sub"),
        "oid": claims.get("oid"),
        "roles": [r for r in (claims.get("roles") or []) if isinstance(r, str)],
    }
    request.session.clear()
    if not is_allowed(s, user):
        log.warning("sign-in denied for %s (roles %s)", user["login"] or user["sub"], user["roles"])
        who = html.escape(user["login"] or user["name"] or "this account")
        return _page("Not allowed", f"<p>{who} isn't allowed to use this dashboard. Ask its owner to give "
                     "you access.</p>", 403)
    request.session["user"] = user
    request.session["login_at"] = int(time.time())
    log.info("signed in: %s", user["login"] or user["sub"])
    return RedirectResponse(target, status_code=303)


@router.post("/logout")
async def logout(request: Request):
    s, err = _settings_or_page()
    if err:
        return err
    if not same_origin(request, s):
        raise HTTPException(403, "Cross-site request refused")
    request.session.clear()
    return RedirectResponse("/auth/signed-out", status_code=303)


@router.get("/signed-out")
async def signed_out():
    return _page("Signed out", '<p><a href="/auth/login">Sign in again</a></p>', 200)


@router.get("/me")
async def me(request: Request):
    s, err = _settings_or_page()
    if err:
        return err
    user = current_user(request, s)
    if user is None:
        return JSONResponse({"detail": "Sign in required"}, status_code=401)
    return {"name": user["name"], "login": user["login"], "auth": not s.disabled}
