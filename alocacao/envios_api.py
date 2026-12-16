"""Cliente HTTP puro para o login Okta (IDX) e a API de serviços do envios.adminml.com.

Fluxo do login (descoberto empiricamente em 15/12/2026):
  1. GET https://login.adminml.com?callbackURL=... -> 302 okta-login-shipping -> 302 auth-meli /oauth2/v1/authorize
  2. A pagina HTML traz `var oktaData = {..., "stateToken": "..."}` (com escapes \\xNN).
  3. POST /idp/idx/introspect {stateToken} -> device-challenge-poll (Okta FastPass loopback);
     cancelamos em authenticatorChallenge.value.cancel.href para obter a remediation `identify`.
  4. POST /idp/idx/identify {stateHandle, identifier} -> challenge-authenticator (campo totp)
  5. POST href do challenge com {stateHandle, credentials:{totp}} -> challenge-authenticator (campo passcode = senha)
  6. POST com {stateHandle, credentials:{passcode}} -> success -> seguir redirects ate envios.adminml.com

A API de servicos exige:
  - cookie de sessao (session_id / _csrf obtidos no login)
  - header `x-csrf-token` = <meta name="csrf-token" content="..."> da pagina
  - header `loadtype: full` (sem ele a API responde 400 VALIDATION_ERRORS)
"""
from __future__ import annotations

import re
import time
from datetime import date, timedelta

import httpx
import pyotp

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)
AUTH_BASE = "https://auth-meli.adminml.com"
ENVIOS_BASE = "https://envios.adminml.com"
LOGIN_START = "https://login.adminml.com?callbackURL=https%3A%2F%2Fenvios.adminml.com"
WEEKLY_PATH = "/logistics/rostering/services/weekly/line-haul/mlp"
ASSIGNMENTS_PATH = "/logistics/rostering/services/assignments/line-haul/mlp"
DETAILS_PATH = "/logistics/rostering/api/services/details"
MAX_RANGE_DAYS = 10


class LoginError(RuntimeError):
    pass


class ApiError(RuntimeError):
    pass


def _state_token_from_html(html: str) -> str:
    try:
        i = html.index("var oktaData = ")
        j = html.index("};", i) + 1
    except ValueError as exc:
        raise LoginError("Pagina de login sem oktaData (layout do Okta mudou?)") from exc
    raw = html[i + len("var oktaData = "):j]
    raw = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), raw)
    match = re.search(r'"stateToken":"([^"]+)"', raw)
    if not match:
        raise LoginError("stateToken nao encontrado no oktaData")
    return match.group(1)


def _csrf_from_html(html: str) -> str:
    match = re.search(r'<meta[^>]+name="csrf-token"[^>]+content="([^"]+)"', html) or re.search(
        r'<meta[^>]+content="([^"]+)"[^>]+name="csrf-token"', html
    )
    if not match:
        raise ApiError("meta csrf-token nao encontrada na pagina")
    return match.group(1)


def _totp_now(secret: str) -> str:
    """Gera o codigo TOTP evitando postar nos ultimos segundos da janela de 30s."""
    remaining = 30 - int(time.time()) % 30
    if remaining < 3:
        time.sleep(remaining + 0.5)
    return pyotp.TOTP(secret).now()


def parse_week_labels(html: str, anchor: date | None = None) -> list[tuple[date, date]]:
    """Le as abas de semana da pagina (ex.: 07/12 - 13/12) e devolve pares (inicio, fim)."""
    if anchor is None:
        day = re.search(r"\?date=(\d{4})-(\d{2})-(\d{2})", html)
        anchor = date(int(day.group(1)), int(day.group(2)), int(day.group(3))) if day else date.today()

    labels = re.findall(r"(\d{2})/(\d{2})\s*[-\u2013]\s*(\d{2})/(\d{2})", html)
    weeks: list[tuple[date, date]] = []
    seen: set[tuple[date, date]] = set()
    for d1, m1, d2, m2 in labels:
        dd1, mm1, dd2, mm2 = int(d1), int(m1), int(d2), int(m2)
        best: tuple[date, date] | None = None
        best_dist = None
        for year in (anchor.year - 1, anchor.year, anchor.year + 1):
            try:
                start = date(year, mm1, dd1)
                end_year = year + 1 if mm2 < mm1 else year
                end = date(end_year, mm2, dd2)
            except ValueError:
                continue
            if end < start:
                continue
            dist = abs((start - anchor).days)
            if best_dist is None or dist < best_dist:
                best, best_dist = (start, end), dist
        if best and best not in seen:
            seen.add(best)
            weeks.append(best)
    weeks.sort()
    return weeks


class EnviosClient:
    def __init__(self, user: str, password: str, totp_secret: str, timeout: float = 40.0) -> None:
        self.user = user
        self.password = password
        self.totp_secret = totp_secret
        self.http = httpx.Client(follow_redirects=False, timeout=timeout, headers={"user-agent": UA})
        self._csrf: str | None = None

    # ---- internos -------------------------------------------------------
    def _idx_headers(self, referer: str) -> dict[str, str]:
        return {
            "accept": "application/json; okta-version=1.0.0",
            "content-type": "application/json; okta-version=1.0.0",
            "origin": AUTH_BASE,
            "referer": referer,
            "x-okta-user-agent-extended": "okta-signin-widget-7.53.0",
            "accept-language": "pt-BR,pt;q=0.9,en;q=0.8",
        }

    def _idx_post(self, url: str, body: dict, headers: dict[str, str]) -> dict:
        r = self.http.post(url, headers=headers, json=body)
        try:
            data = r.json()
        except ValueError as exc:
            raise LoginError(f"Resposta nao-JSON do Okta em {url}: HTTP {r.status_code}") from exc
        if r.status_code >= 400 and not data.get("remediation"):
            msg = _first_message(data) or f"HTTP {r.status_code}"
            raise LoginError(f"Okta recusou a etapa ({url.rsplit('/', 2)[-2:]}): {msg}")
        return data

    def _follow(self, url: str, max_hops: int = 12) -> httpx.Response:
        current = url
        r = self.http.get(current)
        for _ in range(max_hops):
            loc = r.headers.get("location")
            if r.status_code in (301, 302, 303, 307, 308) and loc:
                current = str(httpx.URL(current).join(loc))
                r = self.http.get(current)
                continue
            return r
        raise LoginError("Redirects demais seguindo o login")

    def _has(self, data: dict, name: str) -> bool:
        return any(x.get("name") == name for x in data.get("remediation", {}).get("value", []))

    def _remediation(self, data: dict, name: str) -> dict:
        for item in data.get("remediation", {}).get("value", []):
            if item.get("name") == name:
                return item
        raise LoginError(f"Remediation {name!r} ausente no estado do Okta")

    def _credential_fields(self, challenge: dict) -> list[str]:
        for field in challenge.get("value", []):
            if isinstance(field, dict) and field.get("name") == "credentials":
                return [g.get("name") for g in field.get("form", {}).get("value", []) if g.get("name")]
        return []

    def _pick_totp_authenticator(self, data: dict) -> dict:
        candidates = []
        current = data.get("currentAuthenticator") or data.get("currentAuthenticatorEnrollment")
        if isinstance(current, dict) and isinstance(current.get("value"), dict):
            candidates.append(current["value"])
        for key in ("authenticatorEnrollments", "authenticators"):
            block = data.get(key)
            if isinstance(block, dict) and isinstance(block.get("value"), list):
                candidates.extend(x for x in block["value"] if isinstance(x, dict))
        for auth in candidates:
            methods = auth.get("methods") or []
            if any((m or {}).get("type") == "totp" for m in methods if isinstance(m, dict)):
                return {"id": auth["id"], "methodType": "totp"}
        raise LoginError("Nenhum autenticador TOTP (Okta Verify por codigo) encontrado na conta")

    # ---- publico --------------------------------------------------------
    def login(self) -> None:
        self._csrf = None
        # 1-2. cadeia de redirect ate a pagina do widget com stateToken
        r = self._follow(LOGIN_START)
        html = r.text
        if "oktaData" not in html:
            raise LoginError(f"Pagina de login inesperada: {r.status_code} {str(r.url)[:100]}")
        token = _state_token_from_html(html)
        headers = self._idx_headers(str(r.url))

        # 3. introspect + cancelamento do device challenge (FastPass loopback)
        j = self._idx_post(f"{AUTH_BASE}/idp/idx/introspect", {"stateToken": token}, headers)
        if self._has(j, "device-challenge-poll"):
            challenge = (j.get("authenticatorChallenge") or {}).get("value") or {}
            cancel = challenge.get("cancel") or {}
            if not cancel.get("href"):
                raise LoginError("Device challenge sem formulario de cancelamento")
            j = self._idx_post(cancel["href"], {"stateHandle": j["stateHandle"]}, headers)

        # 4. usuario
        identify = self._remediation(j, "identify")
        j = self._idx_post(
            identify["href"], {"stateHandle": j["stateHandle"], "identifier": self.user}, headers
        )

        # 5. loop: TOTP -> senha -> sucesso
        for _ in range(10):
            if j.get("success"):
                break
            if self._has(j, "challenge-authenticator"):
                ch = self._remediation(j, "challenge-authenticator")
                fields = self._credential_fields(ch)
                if "totp" in fields:
                    creds = {"totp": _totp_now(self.totp_secret)}
                elif "passcode" in fields or "password" in fields:
                    key = "passcode" if "passcode" in fields else "password"
                    creds = {key: self.password}
                else:
                    raise LoginError(f"Desafio com campos nao suportados: {fields}")
                j = self._idx_post(
                    ch["href"], {"stateHandle": j["stateHandle"], "credentials": creds}, headers
                )
                continue
            if self._has(j, "select-authenticator-authenticate"):
                pick = self._remediation(j, "select-authenticator-authenticate")
                j = self._idx_post(
                    pick["href"],
                    {"stateHandle": j["stateHandle"], "authenticator": self._pick_totp_authenticator(j)},
                    headers,
                )
                continue
            raise LoginError(
                f"Estado de login inesperado: {[x.get('name') for x in j.get('remediation', {}).get('value', [])]}"
            )
        if not j.get("success"):
            msg = _first_message(j)
            raise LoginError(f"Login nao concluido: {msg or 'sem sucesso'}")
        self._follow(j["success"]["href"])

    def _refresh_csrf(self, date_hint: str) -> str:
        r = self.http.get(f"{ENVIOS_BASE}{ASSIGNMENTS_PATH}", params={"date": date_hint})
        if r.status_code != 200:
            raise ApiError(f"Nao consegui abrir a pagina de atribuicao (HTTP {r.status_code})")
        self._csrf = _csrf_from_html(r.text)
        return self._csrf

    def _api_headers(self, date_hint: str) -> dict[str, str]:
        csrf = self._csrf or self._refresh_csrf(date_hint)
        return {
            "accept": "application/json, text/plain, */*",
            "x-csrf-token": csrf,
            "loadtype": "full",
            "referer": f"{ENVIOS_BASE}{ASSIGNMENTS_PATH}?date={date_hint}",
            "accept-language": "pt-BR,pt;q=0.9,en;q=0.8",
        }

    def weekly_page(self) -> str:
        r = self.http.get(f"{ENVIOS_BASE}{WEEKLY_PATH}")
        if r.status_code != 200:
            raise ApiError(f"Pagina semanal respondeu HTTP {r.status_code}")
        return r.text

    def weeks(self) -> list[tuple[date, date]]:
        """Todas as semanas exibidas na pagina semanal (abas)."""
        return parse_week_labels(self.weekly_page())

    def fetch_services(self, start: date, end: date) -> list[dict]:
        if (end - start).days + 1 > MAX_RANGE_DAYS:
            raise ApiError(f"Range maior que {MAX_RANGE_DAYS} dias nao e aceito pela API")
        params = {
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "stepType": "middle_mile",
            "channel": "logistics",
        }
        r = self.http.get(
            f"{ENVIOS_BASE}{DETAILS_PATH}", params=params, headers=self._api_headers(start.isoformat())
        )
        if r.status_code == 401:
            # sessao expirou: refaz login e tenta uma vez
            self.login()
            self._refresh_csrf(start.isoformat())
            r = self.http.get(
                f"{ENVIOS_BASE}{DETAILS_PATH}", params=params, headers=self._api_headers(start.isoformat())
            )
        if r.status_code != 200:
            raise ApiError(f"API de servicos HTTP {r.status_code}: {r.text[:300]}")
        payload = r.json()
        return payload.get("data") or []

    def close(self) -> None:
        self.http.close()


def _first_message(data: dict) -> str | None:
    msgs = data.get("messages")
    if isinstance(msgs, dict):
        value = msgs.get("value") or []
        if value and isinstance(value[0], dict):
            return value[0].get("message")
    return None
