"""Sign-in (app/auth.py). A fake identity provider signs real RS256 ID tokens, so Authlib's own checks
(state, nonce, issuer, audience, expiry, signature) run as they would against Entra ID."""
import base64
import hashlib
import json
import pathlib
import time
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

ROOT = pathlib.Path(__file__).parent.parent
METRICS = json.loads((ROOT / "samples/metrics_report.json").read_text())
UPLOAD = json.loads((ROOT / "samples/sample.json").read_text())
TENANT = "00000000-0000-4000-8000-000000000001"
ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"
CLIENT_ID = "11111111-0000-4000-8000-000000000002"
ROLE = "dashboard.user"
BASE = "https://testserver"


class FakeIdP:
    def __init__(self):
        self.key = RSAKey.generate_key(2048, parameters={"kid": "k1", "use": "sig"}, private=True)
        self.metadata = {
            "issuer": ISSUER,
            "authorization_endpoint": "https://idp.test/authorize",
            "token_endpoint": "https://idp.test/token",
            "jwks_uri": "https://idp.test/keys",
            "jwks": {"keys": [self.key.as_dict(private=False)]},
            "_loaded_at": time.time(),        # Authlib: metadata already loaded, no network
        }
        self.claims = {}
        self.exchanges = []

    def id_token(self, **overrides):
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": CLIENT_ID, "iat": now, "nbf": now, "exp": now + 3600,
                  "sub": "user-sub", "oid": "user-oid", "tid": TENANT, "name": "Pat Example",
                  "preferred_username": "pat@example.com", "roles": [ROLE]}
        claims.update(self.claims)
        claims.update(overrides)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode({"alg": "RS256", "kid": "k1"}, claims, self.key)

    async def fetch_access_token(self, redirect_uri=None, **kwargs):
        self.exchanges.append(dict(kwargs, redirect_uri=redirect_uri))
        return {"access_token": "at", "token_type": "Bearer", "expires_in": 3600, "id_token": self.id_token()}


@pytest.fixture()
def env(db, monkeypatch):
    for name in ("AUTH_DISABLED", "VERCEL", "VERCEL_ENV", "VERCEL_BRANCH_URL", "AUTH_ALLOWED_EMAILS",
                 "SESSION_MAX_HOURS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {"OIDC_ISSUER": ISSUER, "OIDC_CLIENT_ID": CLIENT_ID, "OIDC_CLIENT_SECRET": "secret",
                        "SESSION_SECRET": "s" * 40, "AUTH_REQUIRED_ROLE": ROLE, "PUBLIC_BASE_URL": BASE}.items():
        monkeypatch.setenv(name, value)
    from app import auth
    from app.main import app

    auth._clients.clear()
    idp = FakeIdP()
    oidc = auth.oidc_client(auth.settings())
    oidc.server_metadata.clear()
    oidc.server_metadata.update(idp.metadata)
    monkeypatch.setattr(oidc, "fetch_access_token", idp.fetch_access_token)
    return TestClient(app, base_url=BASE), idp


def start(client, next_path="/dashboard/"):
    r = client.get("/auth/login?next=" + quote(next_path, safe=""), follow_redirects=False)
    assert r.status_code == 302, r.text
    return r, parse_qs(urlsplit(r.headers["location"]).query)


def sign_in(client, idp, next_path="/dashboard/", **claims):
    _, q = start(client, next_path)
    idp.claims = dict(claims, nonce=claims.get("nonce", q["nonce"][0]))
    return client.get(f"/auth/callback?code=the-code&state={q['state'][0]}", follow_redirects=False)


# ---- Deny by default ------------------------------------------------------------------

PROTECTED_API = ["/api/caches", "/api/caches/x", "/api/caches/x/series", "/metrics", "/metrics/1",
                 "/uploads", "/uploads/1", "/openapi.json", "/no-such-route"]
PROTECTED_PAGES = ["/", "/dashboard/", "/dashboard/js/main.js", "/docs", "/redoc"]


@pytest.mark.parametrize("path", PROTECTED_API)
def test_api_and_data_routes_need_a_session(env, path):
    client, _ = env
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 401 and r.json() == {"detail": "Sign in required"}


@pytest.mark.parametrize("path", PROTECTED_PAGES)
def test_pages_send_the_browser_to_sign_in(env, path):
    client, _ = env
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/auth/login?next=" + quote(path, safe="")


def test_ingest_and_health_stay_open(env, db, monkeypatch):
    client, _ = env
    assert client.get("/healthz").json() == {"ok": True}
    _, _, token = db.create_cache("alpha")
    assert client.put(f"/ingest/{token}", json=METRICS).status_code == 202      # the token is the credential
    assert client.post(f"/ingest/{token}", json=METRICS).status_code == 202
    assert client.put("/ingest/" + "0" * 64, json=METRICS).status_code == 404   # not 401: no session needed
    monkeypatch.setenv("CACHING_OPEN_INGEST", "1")
    monkeypatch.setenv("UPLOAD_API_KEY", "k" * 40)
    assert client.put("/metrics", json=METRICS).status_code == 202
    assert client.post("/upload", json=UPLOAD, headers={"authorization": "Bearer " + "k" * 40}).status_code == 201


def test_scheduled_jobs_need_cron_secret_not_a_session(env, monkeypatch):
    from app import jobs
    client, _ = env
    monkeypatch.setenv("CRON_SECRET", "c" * 32)
    for path in jobs.JOB_PATHS:
        assert client.post(path, headers={"authorization": "Bearer " + "c" * 32}).status_code == 200
        assert client.post(path).status_code == 401                 # from the job, not the sign-in gate
        assert client.get(path).status_code == 401                  # only POST is open
        assert client.post(path).json() == {"detail": "Unauthorized"}


def test_only_ingest_writes_are_open_under_ingest(env, db):
    client, _ = env
    _, _, token = db.create_cache("alpha")
    assert client.get(f"/ingest/{token}").status_code == 401
    assert client.delete(f"/ingest/{token}").status_code == 401
    assert client.get("/api/registry").status_code == 401
    assert client.post("/api/registry", json={"name": "x"}, headers={"origin": BASE}).status_code == 401


def test_writes_to_read_paths_are_not_open(env):
    client, _ = env
    assert client.delete("/metrics").status_code == 401
    assert client.put("/metrics/1", json=METRICS).status_code == 401
    assert client.put("/metrics/", json=METRICS, follow_redirects=False).status_code == 401


# ---- Signing in ----------------------------------------------------------------------


def test_login_redirect_uses_pkce_state_nonce_and_the_public_base_url(env):
    client, _ = env
    r, q = start(client)
    assert r.headers["location"].startswith("https://idp.test/authorize?")
    assert q["client_id"] == [CLIENT_ID] and q["response_type"] == ["code"]
    assert q["redirect_uri"] == [f"{BASE}/auth/callback"]
    assert set(q["scope"][0].split()) == {"openid", "profile", "email"}
    assert q["code_challenge_method"] == ["S256"] and q["state"][0] and q["nonce"][0]


def test_login_on_another_host_starts_over_on_the_public_one(env):
    from app.main import app

    other = TestClient(app, base_url="https://caching-metrics.vercel.app")
    r = other.get("/auth/login?next=" + quote("/dashboard/#/cache/ABC", safe=""), follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == f"{BASE}/auth/login?next=" + quote("/dashboard/#/cache/ABC", safe="")
    assert "set-cookie" not in r.headers          # no sign-in state left behind on the wrong host
    # a page on the other host goes to its own /auth/login first, which then bounces as above
    assert other.get("/dashboard/", follow_redirects=False).headers["location"] == "/auth/login?next=%2Fdashboard%2F"


def test_login_on_the_public_host_over_http_does_not_bounce(env):
    from app.main import app

    plain = TestClient(app, base_url=BASE.replace("https://", "http://"))   # proxy reporting the wrong scheme
    r = plain.get("/auth/login", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://idp.test/authorize?")


def test_preview_uses_the_branch_url(env, monkeypatch):
    client, _ = env
    branch = "caching-metrics-git-feature-team.vercel.app"
    monkeypatch.delenv("PUBLIC_BASE_URL")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.setenv("VERCEL_BRANCH_URL", branch)
    from app.main import app

    on_branch = TestClient(app, base_url=f"https://{branch}")
    _, q = start(on_branch)
    assert q["redirect_uri"] == [f"https://{branch}/auth/callback"]
    # the deployment's own URL sends sign-in to the branch URL, whose callback is the registered one
    r = client.get("/auth/login", follow_redirects=False)
    assert r.headers["location"] == f"https://{branch}/auth/login?next=%2Fdashboard%2F"


def test_sign_in_round_trip(env):
    client, idp = env
    _, q = start(client, "/dashboard/#/cache/ABC?range=7d")
    idp.claims = {"nonce": q["nonce"][0]}
    r = client.get(f"/auth/callback?code=the-code&state={q['state'][0]}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard/#/cache/ABC?range=7d"
    # the code was exchanged with the PKCE verifier that matches the challenge sent earlier
    verifier = idp.exchanges[-1]["code_verifier"]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert q["code_challenge"] == [challenge]
    assert idp.exchanges[-1]["redirect_uri"] == f"{BASE}/auth/callback"
    assert client.get("/api/caches").status_code == 200
    assert client.get("/dashboard/").status_code == 200
    assert client.get("/auth/me").json() == {"name": "Pat Example", "login": "pat@example.com", "auth": True}


def test_session_cookie_is_secure_httponly_and_lax(env):
    client, idp = env
    r = sign_in(client, idp)
    cookie = r.headers["set-cookie"].lower()
    assert "cm_session=" in cookie and "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_missing_role_is_refused(env):
    client, idp = env
    r = sign_in(client, idp, roles=["something.else"])
    assert r.status_code == 403 and "pat@example.com" in r.text and "allowed" in r.text
    assert client.get("/api/caches").status_code == 401


def test_email_allowlist_case_insensitive_with_upn_fallback(env, monkeypatch):
    client, idp = env
    monkeypatch.delenv("AUTH_REQUIRED_ROLE")
    monkeypatch.setenv("AUTH_ALLOWED_EMAILS", "someone@example.com, PAT@Example.com")
    assert sign_in(client, idp, roles=None).status_code == 303          # no email claim: preferred_username
    assert client.get("/api/caches").status_code == 200
    client.cookies.clear()
    assert sign_in(client, idp, email="intruder@example.net").status_code == 403


def test_role_and_allowlist_together_need_both(env, monkeypatch):
    client, idp = env
    monkeypatch.setenv("AUTH_ALLOWED_EMAILS", "pat@example.com")
    assert sign_in(client, idp, roles=[]).status_code == 403
    assert sign_in(client, idp).status_code == 303


@pytest.mark.parametrize("claims", [
    {"iss": "https://login.microsoftonline.com/another-tenant/v2.0"},
    {"aud": "someone-elses-app"},
    {"nonce": "not-the-one-we-sent"},
    {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200, "nbf": int(time.time()) - 7200},
])
def test_bad_id_tokens_fail_sign_in(env, claims):
    client, idp = env
    r = sign_in(client, idp, **claims)
    assert r.status_code == 400 and "Sign-in failed" in r.text
    assert client.get("/api/caches").status_code == 401


def test_token_signed_by_another_key_fails(env):
    client, idp = env
    idp.key = RSAKey.generate_key(2048, parameters={"kid": "k1"}, private=True)   # metadata still has the old key
    assert sign_in(client, idp).status_code == 400
    assert client.get("/api/caches").status_code == 401


def test_callback_with_a_forged_state_fails(env):
    client, idp = env
    start(client)
    r = client.get("/auth/callback?code=the-code&state=forged", follow_redirects=False)
    assert r.status_code == 400 and not idp.exchanges          # no code exchange attempted


def test_error_from_the_identity_provider_is_shown_escaped(env):
    client, _ = env
    r = client.get("/auth/callback?error=access_denied&error_description=%3Cscript%3Ex%3C/script%3E")
    assert r.status_code == 403 and "<script>" not in r.text and "&lt;script&gt;" in r.text


@pytest.mark.parametrize("target", ["//evil.example/x", "https://evil.example/", "/\\evil.example", "javascript:x",
                                    "/ok\r\nSet-Cookie: x=y"])
def test_next_cannot_leave_the_site(env, target):
    client, idp = env
    r = sign_in(client, idp, next_path=target)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard/"


# ---- Staying signed in ---------------------------------------------------------------


def test_session_expires_after_max_hours(env, monkeypatch):
    client, idp = env
    sign_in(client, idp)
    from app import auth

    real = time.time
    monkeypatch.setattr(auth.time, "time", lambda: real() + 12 * 3600 + 5)
    assert client.get("/api/caches").status_code == 401


def test_access_follows_the_current_settings(env, monkeypatch):
    client, idp = env
    sign_in(client, idp)
    assert client.get("/api/caches").status_code == 200
    monkeypatch.setenv("AUTH_REQUIRED_ROLE", "admins.only")      # role changed: existing sessions lose access
    assert client.get("/api/caches").status_code == 401


def test_tampered_or_resigned_cookie_is_ignored(env, monkeypatch):
    client, idp = env
    sign_in(client, idp)
    value = client.cookies.get("cm_session")
    client.cookies.clear()
    client.cookies.set("cm_session", value[:-2] + ("AA" if not value.endswith("AA") else "BB"))
    assert client.get("/api/caches").status_code == 401
    client.cookies.clear()
    client.cookies.set("cm_session", value)
    assert client.get("/api/caches").status_code == 200
    monkeypatch.setenv("SESSION_SECRET", "t" * 40)                # rotating the secret signs everyone out
    assert client.get("/api/caches").status_code == 401


def test_logout_needs_same_origin_and_clears_the_session(env):
    client, idp = env
    sign_in(client, idp)
    assert client.post("/auth/logout").status_code == 403                                     # no Origin
    assert client.post("/auth/logout", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/caches").status_code == 200
    r = client.post("/auth/logout", headers={"origin": BASE}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/auth/signed-out"
    assert client.get("/api/caches").status_code == 401
    assert client.get("/auth/me").status_code == 401


# ---- Configuration ----------------------------------------------------------------------


def test_misconfigured_sign_in_fails_closed_but_ingest_keeps_working(env, db, monkeypatch):
    client, _ = env
    _, _, token = db.create_cache("alpha")
    monkeypatch.delenv("OIDC_CLIENT_SECRET")
    r = client.get("/api/caches")
    assert r.status_code == 500 and "isn't configured" in r.json()["detail"]
    assert client.get("/dashboard/", follow_redirects=False).status_code == 500
    assert client.get("/auth/login", follow_redirects=False).status_code == 500
    assert client.put(f"/ingest/{token}", json=METRICS).status_code == 202
    assert client.get("/healthz").status_code == 200


def _config(**overrides):
    from app import auth

    env = {"OIDC_ISSUER": ISSUER, "OIDC_CLIENT_ID": CLIENT_ID, "OIDC_CLIENT_SECRET": "x",
           "SESSION_SECRET": "s" * 40, "AUTH_REQUIRED_ROLE": ROLE}
    env.update(overrides)
    return auth.load_settings({k: v for k, v in env.items() if v is not None})


@pytest.mark.parametrize("overrides, message", [
    ({"OIDC_ISSUER": "https://login.microsoftonline.com/common/v2.0"}, "multi-tenant"),
    ({"OIDC_ISSUER": "https://login.microsoftonline.com/organizations/v2.0"}, "multi-tenant"),
    ({"OIDC_ISSUER": "http://login.microsoftonline.com/x/v2.0"}, "https://"),
    ({"SESSION_SECRET": "short"}, "SESSION_SECRET"),
    ({"AUTH_REQUIRED_ROLE": None}, "nobody can be let in"),
    ({"PUBLIC_BASE_URL": "https://metrics.example.com/dashboard"}, "PUBLIC_BASE_URL"),
    ({"OIDC_CLIENT_ID": None}, "OIDC_CLIENT_ID"),
    ({"VERCEL": "1", "VERCEL_ENV": "production"}, "PUBLIC_BASE_URL must be set in production"),
    ({"VERCEL": "1", "VERCEL_ENV": "production", "VERCEL_BRANCH_URL": "x-git-main-team.vercel.app"},
     "PUBLIC_BASE_URL must be set in production"),
])
def test_bad_configuration_is_refused(overrides, message):
    from app import auth

    with pytest.raises(auth.ConfigError, match=message):
        _config(**overrides)


def test_auth_disabled_only_off_vercel():
    from app import auth

    assert auth.load_settings({"AUTH_DISABLED": "1"}).disabled is True
    with pytest.raises(auth.ConfigError):                      # on Vercel it needs the real settings
        auth.load_settings({"AUTH_DISABLED": "1", "VERCEL": "1"})
    assert _config(AUTH_DISABLED="1", VERCEL="1").disabled is False


def test_public_base_url_by_environment():
    branch = "caching-metrics-git-feature-team.vercel.app"
    assert _config(VERCEL="1", VERCEL_ENV="preview", VERCEL_BRANCH_URL=branch).base_url == f"https://{branch}"
    assert _config(VERCEL="1", VERCEL_ENV="preview", VERCEL_BRANCH_URL=branch,
                   PUBLIC_BASE_URL="https://metrics-dev.example.com").base_url == "https://metrics-dev.example.com"
    assert _config(VERCEL="1", VERCEL_ENV="preview").base_url is None          # falls back to the request's host
    assert _config(VERCEL="1", VERCEL_ENV="production",
                   PUBLIC_BASE_URL="https://metrics.example.com").base_url == "https://metrics.example.com"
    assert _config().base_url is None                                          # off Vercel it stays optional


def test_unreachable_identity_provider_is_a_clear_error(env, monkeypatch):
    client, idp = env
    import httpx
    from app import auth

    oidc = auth.oidc_client(auth.settings())

    async def down(*a, **k):
        raise httpx.ConnectError("no route to host")

    _, q = start(client)
    monkeypatch.setattr(oidc, "fetch_access_token", down)
    r = client.get(f"/auth/callback?code=c&state={q['state'][0]}", follow_redirects=False)
    assert r.status_code == 502 and "reach the identity provider" in r.text
    monkeypatch.setattr(oidc, "create_authorization_url", down)
    assert client.get("/auth/login", follow_redirects=False).status_code == 502
