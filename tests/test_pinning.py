import json

import pytest

import pinning

BASE = {
    "Type": "com.apple.configuration.content-cache.settings",
    "Identifier": "CONFIG-ID",
    "ServerToken": "OLD-TOKEN",
    "Payload": {"ManagementStatusTarget": "https://cache-metrics.example.com:8000/metrics",
                "ManagementReportingInterval": 300},
}
URL = "https://trusted.example.com/ca.pem"
PEM = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"


def test_build_links_config_to_asset():
    asset, config = pinning.build(BASE, URL, "signedByCACert")
    assert asset["Type"] == "com.apple.asset.credential.certificate"
    assert asset["Payload"]["Reference"] == {"DataURL": URL, "ContentType": "application/pem"}
    assert asset["Payload"]["Authentication"] == {"Type": "None"}
    p = config["Payload"]
    assert p["ManagementSecurityConfig"] == "signedByCACert"
    assert p["ManagementStatusCertificateReference"] == asset["Identifier"]
    # existing keys and the declaration Identifier are kept; ServerToken is a new revision
    assert p["ManagementReportingInterval"] == 300
    assert config["Identifier"] == "CONFIG-ID"
    assert config["ServerToken"] != "OLD-TOKEN"


def test_build_does_not_modify_base():
    before = json.dumps(BASE)
    pinning.build(BASE, URL, "specificServerCert")
    assert json.dumps(BASE) == before


def test_asset_id_is_reused_when_given():
    asset, config = pinning.build(BASE, URL, "signedByCACert", asset_id="KEEP-ME")
    assert asset["Identifier"] == "KEEP-ME"
    assert config["Payload"]["ManagementStatusCertificateReference"] == "KEEP-ME"


@pytest.mark.parametrize("kwargs", [
    {"data_url": "http://x/ca.pem", "mode": "signedByCACert"},
    {"data_url": URL, "mode": "no-cert"},
    {"data_url": URL, "mode": "signedByCACert", "target_url": "http://h:8000/metrics"},
])
def test_build_rejects_bad_input(kwargs):
    with pytest.raises(ValueError):
        pinning.build(BASE, **kwargs)


def test_build_requires_https_target_in_base():
    base = json.loads(json.dumps(BASE))
    base["Payload"]["ManagementStatusTarget"] = "http://h:8000/metrics"
    with pytest.raises(ValueError, match="https"):
        pinning.build(base, URL, "signedByCACert")


def test_target_url_override():
    _, config = pinning.build(BASE, URL, "signedByCACert", target_url="https://new:8443/metrics")
    assert config["Payload"]["ManagementStatusTarget"] == "https://new:8443/metrics"


def test_check_pem(tmp_path):
    ok = tmp_path / "ok.pem"
    ok.write_text(PEM)
    pinning.check_pem(str(ok))
    two = tmp_path / "two.pem"
    two.write_text(PEM + PEM)
    with pytest.raises(ValueError, match="exactly one"):
        pinning.check_pem(str(two))
    key = tmp_path / "key.pem"
    key.write_text(PEM + "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----\n")
    with pytest.raises(ValueError, match="private key"):
        pinning.check_pem(str(key))


def test_cli_writes_files_and_keeps_asset_id(tmp_path, capsys):
    cert = tmp_path / "ca.pem"
    cert.write_text(PEM)
    base = tmp_path / "base.json"
    base.write_text(json.dumps(BASE))
    out = tmp_path / "out"
    args = ["--data-url", URL, "--cert", str(cert), "--base", str(base), "--out", str(out)]
    assert pinning.main(args) == 0
    first = json.loads((out / "asset.certificate.json").read_text())
    assert pinning.main(args) == 0
    second = json.loads((out / "asset.certificate.json").read_text())
    assert first["Identifier"] == second["Identifier"]
    cfg = json.loads((out / "content-cache.settings.pinned.json").read_text())
    assert cfg["Payload"]["ManagementStatusCertificateReference"] == first["Identifier"]


def test_cli_reports_errors(tmp_path, capsys):
    assert pinning.main(["--data-url", URL, "--cert", str(tmp_path / "missing.pem")]) == 1
    assert "error:" in capsys.readouterr().err
