"""Security headers on every response.

The dashboard loads only its own scripts and styles and makes requests only to this site, so its
Content-Security-Policy can be 'self' and nothing more. FastAPI's /docs and /redoc pages load Swagger UI
and ReDoc from a CDN with inline scripts, so they don't get it (they need sign-in, and production turns
them off).

Referrer-Policy is same-origin, not no-referrer: under no-referrer, browsers send "Origin: null" on
same-origin POSTs, and the sign-in's cross-site request check (auth.same_origin) relies on that header.
"""
CSP = "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'"
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}
HSTS = "max-age=63072000; includeSubDomains"
NO_CSP_PREFIXES = ("/docs", "/redoc")


def _https(request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


async def security_headers(request, call_next):
    response = await call_next(request)
    for name, value in HEADERS.items():
        response.headers.setdefault(name, value)
    if not request.url.path.startswith(NO_CSP_PREFIXES):
        response.headers.setdefault("Content-Security-Policy", CSP)
    if _https(request):
        response.headers.setdefault("Strict-Transport-Security", HSTS)
    return response
