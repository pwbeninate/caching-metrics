"""Admin API for the cache registry: register caches, rename and revoke them, issue and revoke tokens.

Every route needs a signed-in user (the sign-in gate covers /api/*), and every change must come from
this site (same-origin check against cross-site request forgery).

A token is returned once, in the response that issues it, as the cache's ingest URL and a ready-to-use
content-cache settings declaration. The server keeps only its hash.

On a Vercel preview whose ingest URL is a *.vercel.app host, Vercel Deployment Protection answers before
the app does, and a cache can't sign in to Vercel. There the URL carries the project's Protection Bypass
for Automation secret (VERCEL_AUTOMATION_BYPASS_SECRET) as ?x-vercel-protection-bypass=, the form for
clients that can't send headers. Production uses a custom domain, which that protection doesn't cover,
so its URLs never carry the secret.
"""
import os
import uuid
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import auth, db

REPORTING_INTERVAL = 300   # seconds between reports; the 24 h chart uses 5-minute buckets
DECLARATION_TYPE = "com.apple.configuration.content-cache.settings"
BYPASS_PARAM = "x-vercel-protection-bypass"
NO_BYPASS_WARNING = ("This preview URL is behind Vercel Authentication, so caches will get 401. Add a Protection "
                     "Bypass for Automation secret in the project's Deployment Protection settings, redeploy, "
                     "then issue a new token.")

router = APIRouter(prefix="/api/registry")
changes = [Depends(auth.require_same_origin)]


class CacheIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    notes: str = Field("", max_length=1000)


class CachePatch(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    notes: Optional[str] = Field(None, max_length=1000)


def public_base(request: Request) -> str:
    """This server's public origin: PUBLIC_BASE_URL (or a preview's branch URL), else this request's host."""
    try:
        s = auth.settings()
    except auth.ConfigError:
        s = None
    if s is not None and s.base_url:
        return s.base_url
    return (os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/") or f"{request.url.scheme}://{request.url.netloc}"


def ingest_target(request: Request, token: str) -> Tuple[str, Optional[str]]:
    """The URL a cache reports to with this token, and a warning when no cache could reach it."""
    base = public_base(request)
    target = f"{base}/ingest/{token}"
    protected = (os.environ.get("VERCEL_ENV") == "preview"
                 and (urlsplit(base).hostname or "").endswith(".vercel.app"))
    if not protected:
        return target, None
    secret = os.environ.get("VERCEL_AUTOMATION_BYPASS_SECRET") or ""
    if not secret:
        return target, NO_BYPASS_WARNING
    return f"{target}?{BYPASS_PARAM}={quote(secret, safe='')}", None


def declaration(cache: Dict[str, Any], target: str) -> Dict[str, Any]:
    """The cache's content-cache settings declaration. The Identifier stays the same for a cache, so a
    redeployed declaration replaces the old one; the ServerToken changes with each issue."""
    return {
        "Type": DECLARATION_TYPE,
        "Identifier": cache["declaration_id"],
        "ServerToken": str(uuid.uuid4()).upper(),
        "Payload": {"ManagementStatusTarget": target, "ManagementReportingInterval": REPORTING_INTERVAL},
    }


def _issued(request: Request, cache: Dict[str, Any], token_row: Dict[str, Any], token: str, status: int):
    target, warning = ingest_target(request, token)
    body = {"cache": cache, "token": token_row, "target_url": target, "declaration": declaration(cache, target)}
    if warning:
        body["warning"] = warning
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def _found(cache: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if cache is None:
        raise HTTPException(404, "Not found")
    return cache


@router.get("")
def list_caches():
    return db.list_registry()


@router.post("", status_code=201, dependencies=changes)
def register(body: CacheIn, request: Request):
    cache, token_row, token = db.create_cache(body.name, body.notes)
    return _issued(request, cache, token_row, token, 201)


@router.patch("/{cache_id}", dependencies=changes)
def update(cache_id: int, body: CachePatch):
    return _found(db.update_cache(cache_id, body.name, body.notes))


@router.post("/{cache_id}/revoke", dependencies=changes)
def revoke(cache_id: int):
    return _found(db.revoke_cache(cache_id))


@router.post("/{cache_id}/tokens", status_code=201, dependencies=changes)
def new_token(cache_id: int, request: Request):
    issued = db.issue_token(cache_id)
    if issued is None:
        if db.get_registered(cache_id) is None:
            raise HTTPException(404, "Not found")
        raise HTTPException(409, "This cache is revoked")
    return _issued(request, *issued, 201)


@router.post("/{cache_id}/tokens/{token_id}/revoke", dependencies=changes)
def revoke_token(cache_id: int, token_id: int):
    return _found(db.revoke_token(cache_id, token_id))
