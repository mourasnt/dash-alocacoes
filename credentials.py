"""Armazenamento e leitura das credenciais do Okta.

Prioridade:
  1. Windows Credential Manager (via `keyring`)
  2. Variaveis de ambiente ENVIOS_USER, ENVIOS_PASSWORD, ENVIOS_TOTP_SECRET

Nada de segredo vai para arquivo do projeto, .env ou linha de comando.
"""
from __future__ import annotations

import getpass
import os
import sys

SERVICE_NAME = "envios-alocacao"
KEY_USER = "okta-user"
KEY_PASSWORD = "okta-password"
KEY_TOTP = "okta-totp-secret"

ENV_NAMES = {
    "user": "ENVIOS_USER",
    "password": "ENVIOS_PASSWORD",
    "totp": "ENVIOS_TOTP_SECRET",
}


class CredentialsError(RuntimeError):
    pass


def _keyring_get(key: str) -> str | None:
    try:
        import keyring  # import tardio: se nao estiver instalado, cai para env
    except Exception:
        return None
    try:
        value = keyring.get_password(SERVICE_NAME, key)
    except Exception:
        return None
    return value or None


def _keyring_set(key: str, value: str) -> bool:
    try:
        import keyring
    except Exception:
        return False
    try:
        keyring.set_password(SERVICE_NAME, key, value)
        return True
    except Exception:
        return False


def resolve() -> tuple[str, str, str]:
    """Devolve (usuario, senha, segredo_totp)."""
    user = _keyring_get(KEY_USER) or os.environ.get(ENV_NAMES["user"]) or ""
    password = _keyring_get(KEY_PASSWORD) or os.environ.get(ENV_NAMES["password"]) or ""
    totp = _keyring_get(KEY_TOTP) or os.environ.get(ENV_NAMES["totp"]) or ""
    user = user.strip()
    totp = "".join(totp.split()).upper()
    missing = [
        label
        for label, value in (("usuario", user), ("senha", password), ("segredo TOTP", totp))
        if not value
    ]
    if missing:
        raise CredentialsError(
            "Credenciais ausentes: "
            + ", ".join(missing)
            + ". Rode `python extract.py --setup` (recomendado) ou defina as variaveis "
            + "ENVIOS_USER/ENVIOS_PASSWORD/ENVIOS_TOTP_SECRET."
        )
    return user, password, totp


def _read_value(prompt: str, secret: bool) -> str:
    if sys.stdin is not None and sys.stdin.isatty() and sys.stdout.isatty():
        if secret:
            return getpass.getpass(prompt)
        return input(prompt)
    # Entrada via pipe/arquivo (ex.: configuracao automatizada)
    for line in sys.stdin:
        value = line.rstrip("\r\n")
        if value:
            return value
    raise CredentialsError(f"Sem entrada para: {prompt.strip()}")


def setup() -> None:
    """Pergunta as credenciais e grava no Windows Credential Manager."""
    print("Configurando credenciais do envios (gravadas no Windows Credential Manager).")
    user = _read_value("Usuario Okta (ext_...): ", secret=False).strip()
    password = _read_value("Senha: ", secret=True)
    totp = "".join(_read_value("Segredo TOTP (Base32): ", secret=True).split()).upper()
    if not (user and password and totp):
        raise CredentialsError("Valores vazios; nada foi salvo.")
    ok = True
    for key, value in ((KEY_USER, user), (KEY_PASSWORD, password), (KEY_TOTP, totp)):
        ok = _keyring_set(key, value) and ok
    if not ok:
        raise CredentialsError(
            "Nao consegui gravar no Credential Manager (keyring indisponivel?). "
            "Use as variaveis de ambiente ENVIOS_USER/ENVIOS_PASSWORD/ENVIOS_TOTP_SECRET."
        )
    print("Credenciais salvas em", SERVICE_NAME, "(usuario, senha e segredo TOTP).")
