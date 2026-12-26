"""Generate the DDM declarations that pin the metrics server's certificate.

Writes two declarations (JSON) into --out (default ./declarations):

  asset.certificate.json                com.apple.asset.credential.certificate; the device
                                        downloads the PEM from --data-url
  content-cache.settings.pinned.json    the base content-cache settings with
                                        ManagementSecurityConfig and
                                        ManagementStatusCertificateReference added

Modes (ManagementSecurityConfig):
  signedByCACert      the server cert must be signed by the pinned certificate. Pin the CA
                      (certs/ca.pem). Survives server cert renewal. (default)
  specificServerCert  the server cert must equal the pinned certificate. Pin the leaf
                      (certs/server.pem). Must be re-deployed whenever the server cert is renewed.

Usage:
  python pinning.py --data-url https://trusted.example.com/ca.pem [--mode signedByCACert]
                    [--cert certs/ca.pem] [--target-url https://host:8000/ingest/<token>]

--data-url must be https and reachable by the device, and its certificate must already be
trusted by the device. Don't host it on this service if this service uses the private CA.
Make sure the MDM delivers both declarations; the settings declaration refers to the asset
by Identifier.
"""
import argparse
import json
import os
import sys
import uuid
from typing import Any, Dict, Optional, Tuple

MODES = ("signedByCACert", "specificServerCert")
DEFAULT_CERT = {"signedByCACert": "certs/ca.pem", "specificServerCert": "certs/server.pem"}
ASSET_TYPE = "com.apple.asset.credential.certificate"
BASE_CONFIG = "declarations/content-cache.settings.json"
ASSET_FILE = "asset.certificate.json"
CONFIG_FILE = "content-cache.settings.pinned.json"


def check_pem(path: str) -> None:
    """The asset must contain exactly one PEM certificate."""
    with open(path, "rb") as f:
        data = f.read()
    n = data.count(b"-----BEGIN CERTIFICATE-----")
    if n != 1:
        raise ValueError(
            f"{path} must contain exactly one certificate (found {n}); "
            "the device installs only the first and ignores the rest."
        )
    if b"PRIVATE KEY" in data:
        raise ValueError(f"{path} contains a private key; refusing to publish it as an asset.")


def build(
    base_config: Dict[str, Any],
    data_url: str,
    mode: str,
    asset_id: Optional[str] = None,
    target_url: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return (asset declaration, pinned settings declaration)."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    if not data_url.startswith("https://"):
        raise ValueError("--data-url must start with https:// (required for certificate assets)")
    if target_url is not None and not target_url.startswith("https://"):
        raise ValueError("--target-url must be https:// for pinning to apply")

    asset_id = asset_id or str(uuid.uuid4()).upper()
    asset = {
        "Type": ASSET_TYPE,
        "Identifier": asset_id,
        "ServerToken": str(uuid.uuid4()).upper(),
        "Payload": {
            "Reference": {"DataURL": data_url, "ContentType": "application/pem"},
            # Plain GET. The default (MDM) would send the device identity to the data URL.
            "Authentication": {"Type": "None"},
        },
    }

    config = json.loads(json.dumps(base_config))  # deep copy
    payload = config.setdefault("Payload", {})
    if target_url is not None:
        payload["ManagementStatusTarget"] = target_url
    target = payload.get("ManagementStatusTarget", "")
    if not target.startswith("https://"):
        raise ValueError("The base declaration's ManagementStatusTarget must be https:// for pinning.")
    payload["ManagementSecurityConfig"] = mode
    payload["ManagementStatusCertificateReference"] = asset_id
    config["ServerToken"] = str(uuid.uuid4()).upper()  # new revision, same Identifier
    return asset, config


def _write(path: str, doc: Dict[str, Any]) -> None:
    with open(path, "w") as f:
        json.dump(doc, f, indent=4)
        f.write("\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-url", required=True, help="https URL where the device downloads the PEM")
    ap.add_argument("--mode", choices=MODES, default="signedByCACert")
    ap.add_argument("--cert", help="PEM to pin (default depends on mode)")
    ap.add_argument("--target-url", help="set ManagementStatusTarget (must be https)")
    ap.add_argument("--base", default=BASE_CONFIG, help="base settings declaration")
    ap.add_argument("--out", default="declarations")
    args = ap.parse_args(argv)

    cert = args.cert or DEFAULT_CERT[args.mode]
    try:
        check_pem(cert)
        with open(args.base) as f:
            base = json.load(f)
        asset_path = os.path.join(args.out, ASSET_FILE)
        asset_id = None
        if os.path.exists(asset_path):  # keep the Identifier stable across re-runs
            with open(asset_path) as f:
                asset_id = json.load(f).get("Identifier")
        asset, config = build(base, args.data_url, args.mode, asset_id, args.target_url)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    os.makedirs(args.out, exist_ok=True)
    _write(asset_path, asset)
    _write(os.path.join(args.out, CONFIG_FILE), config)
    print(f"Pinning {cert} ({args.mode})")
    print(f"  asset:  {asset_path}   (host {cert} at {args.data_url})")
    print(f"  config: {os.path.join(args.out, CONFIG_FILE)}")
    if "REPLACE_WITH" in config["Payload"]["ManagementStatusTarget"]:
        print("  note: ManagementStatusTarget still has a REPLACE_WITH_ placeholder; use --target-url or edit it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
