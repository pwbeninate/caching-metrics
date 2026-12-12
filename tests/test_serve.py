import pytest

from serve import load_config


def test_defaults_are_plain_http():
    assert load_config({}) == {"host": "0.0.0.0", "port": 8000}


def test_host_and_port_overrides():
    cfg = load_config({"CACHING_HOST": "127.0.0.1", "CACHING_PORT": "9000"})
    assert cfg == {"host": "127.0.0.1", "port": 9000}


def test_cert_and_key_enable_tls(tmp_path):
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    cert.write_text("x")
    key.write_text("x")
    cfg = load_config({"CACHING_TLS_CERT": str(cert), "CACHING_TLS_KEY": str(key),
                       "CACHING_TLS_KEY_PASSWORD": "pw"})
    assert cfg["ssl_certfile"] == str(cert)
    assert cfg["ssl_keyfile"] == str(key)
    assert cfg["ssl_keyfile_password"] == "pw"


def test_only_one_of_cert_and_key_is_an_error(tmp_path):
    f = tmp_path / "c.pem"
    f.write_text("x")
    with pytest.raises(ValueError, match="both"):
        load_config({"CACHING_TLS_CERT": str(f)})
    with pytest.raises(ValueError, match="both"):
        load_config({"CACHING_TLS_KEY": str(f)})


def test_missing_files_are_an_error(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        load_config({"CACHING_TLS_CERT": str(tmp_path / "no"), "CACHING_TLS_KEY": str(tmp_path / "no2")})


def test_bad_port():
    with pytest.raises(ValueError, match="CACHING_PORT"):
        load_config({"CACHING_PORT": "abc"})
