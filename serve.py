"""Launch the service, with HTTPS when a certificate and key are configured.

Environment:
  CACHING_HOST              bind address (default 0.0.0.0)
  CACHING_PORT              port (default 8000)
  CACHING_TLS_CERT          path to the server certificate (PEM, include the chain if any)
  CACHING_TLS_KEY           path to its private key (PEM)
  CACHING_TLS_KEY_PASSWORD  passphrase for the key, if it is encrypted

With neither TLS variable set the service speaks plain HTTP. Setting only one is an error.
Sign-in settings (see app/auth.py) are checked here too, so a misconfigured server stops at startup.
"""
import os
import sys
from typing import Any, Dict, Mapping


def load_config(env: Mapping[str, str]) -> Dict[str, Any]:
    cert = env.get("CACHING_TLS_CERT") or None
    key = env.get("CACHING_TLS_KEY") or None
    if bool(cert) != bool(key):
        raise ValueError("Set both CACHING_TLS_CERT and CACHING_TLS_KEY, or neither.")
    for label, path in (("CACHING_TLS_CERT", cert), ("CACHING_TLS_KEY", key)):
        if path and not os.path.isfile(path):
            raise ValueError(f"{label} points to a file that does not exist: {path}")
    try:
        port = int(env.get("CACHING_PORT", "8000"))
    except ValueError:
        raise ValueError("CACHING_PORT must be an integer.") from None
    cfg: Dict[str, Any] = {"host": env.get("CACHING_HOST", "0.0.0.0"), "port": port}
    if cert:
        cfg["ssl_certfile"] = cert
        cfg["ssl_keyfile"] = key
        if env.get("CACHING_TLS_KEY_PASSWORD"):
            cfg["ssl_keyfile_password"] = env["CACHING_TLS_KEY_PASSWORD"]
    return cfg


def main() -> None:
    try:
        cfg = load_config(os.environ)
    except ValueError as e:
        sys.exit(f"error: {e}")
    from app import auth

    try:
        if auth.load_settings(os.environ).disabled:
            print("warning: AUTH_DISABLED is set: anyone who can reach this server can read its data.", flush=True)
    except auth.ConfigError as e:
        sys.exit(f"error: {e} (or set AUTH_DISABLED=1 for local development)")
    import uvicorn

    scheme = "https" if "ssl_certfile" in cfg else "http"
    print(f"Serving {scheme}://{cfg['host']}:{cfg['port']}", flush=True)
    uvicorn.run("app.main:app", **cfg)


if __name__ == "__main__":
    main()
