"""Configuracao do microservico a partir de variaveis de ambiente."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    database_url: str
    enviyos_user: str
    enviyos_password: str
    enviyos_totp_secret: str
    poll_interval_seconds: float
    grpc_port: int
    grpc_api_key: str
    retention_days: int


def _value(name: str, default: str = "") -> str:
    """Le a variavel de ambiente ou o arquivo apontado por NAME_FILE (docker secrets)."""
    file_name = os.environ.get(f"{name}_FILE")
    if file_name:
        path = Path(file_name)
        if not path.is_file():
            raise ConfigError(f"{name}_FILE aponta para arquivo inexistente: {file_name}")
        return path.read_text(encoding="utf-8").strip()
    return os.environ.get(name, default)


def _int(name: str, default: int) -> int:
    raw = _value(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} invalido: {raw!r}") from exc


def _float(name: str, default: float) -> float:
    raw = _value(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} invalido: {raw!r}") from exc


def load_settings() -> Settings:
    database_url = _value("DATABASE_URL")
    if not database_url:
        raise ConfigError("DATABASE_URL nao definida")
    user = _value("ENVIOS_USER")
    password = _value("ENVIOS_PASSWORD")
    totp = "".join(_value("ENVIOS_TOTP_SECRET").split()).upper()
    missing = [
        name
        for name, value in (
            ("ENVIOS_USER", user),
            ("ENVIOS_PASSWORD", password),
            ("ENVIOS_TOTP_SECRET", totp),
        )
        if not value
    ]
    if missing:
        raise ConfigError("Variaveis ausentes: " + ", ".join(missing))
    interval = _float("POLL_INTERVAL_SECONDS", 900.0)
    if interval <= 0:
        raise ConfigError("POLL_INTERVAL_SECONDS deve ser > 0")
    port = _int("GRPC_PORT", 50051)
    retention = _int("RETENTION_DAYS", 0)
    return Settings(
        database_url=database_url,
        enviyos_user=user,
        enviyos_password=password,
        enviyos_totp_secret=totp,
        poll_interval_seconds=interval,
        grpc_port=port,
        grpc_api_key=_value("GRPC_API_KEY", ""),
        retention_days=max(0, retention),
    )
