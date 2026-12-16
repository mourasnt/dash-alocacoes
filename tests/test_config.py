from __future__ import annotations

import pytest

from alocacao.config import ConfigError, load_settings


def _base_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("ENVIOS_USER", "ext_user")
    monkeypatch.setenv("ENVIOS_PASSWORD", "pw")
    monkeypatch.setenv("ENVIOS_TOTP_SECRET", "abcd efgh")
    for name in ("POLL_INTERVAL_SECONDS", "GRPC_PORT", "GRPC_API_KEY", "RETENTION_DAYS"):
        monkeypatch.delenv(name, raising=False)
    for name in ("ENVIOS_PASSWORD_FILE", "ENVIOS_TOTP_SECRET_FILE", "ENVIOS_USER_FILE"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_load_settings_defaults_and_totp_normalization(monkeypatch, tmp_path):
    _base_env(monkeypatch, tmp_path)
    settings = load_settings()
    assert settings.enviyos_user == "ext_user"
    assert settings.enviyos_totp_secret == "ABCDEFGH"
    assert settings.poll_interval_seconds == 900.0
    assert settings.grpc_port == 50051
    assert settings.grpc_api_key == ""
    assert settings.retention_days == 0


def test_load_settings_reads_docker_secret_file_and_validates(monkeypatch, tmp_path):
    _base_env(monkeypatch, tmp_path)
    secret = tmp_path / "totp"
    secret.write_text("wxyz 1234\n", encoding="utf-8")
    monkeypatch.delenv("ENVIOS_TOTP_SECRET")
    monkeypatch.setenv("ENVIOS_TOTP_SECRET_FILE", str(secret))
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "60")
    settings = load_settings()
    assert settings.enviyos_totp_secret == "WXYZ1234"
    assert settings.poll_interval_seconds == 60.0

    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "abc")
    with pytest.raises(ConfigError):
        load_settings()

    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "60")
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(ConfigError):
        load_settings()
