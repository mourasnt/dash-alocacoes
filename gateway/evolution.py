"""Cliente HTTP minimo para a Evolution API (WhatsApp)."""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import quote


class EvolutionError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class EvolutionClient:
    def __init__(
        self, base_url: str, instance: str, api_key: str = "", timeout: float = 30.0
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.instance = instance
        self.api_key = api_key
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: dict | None = None) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["apikey"] = self.api_key
        request = urllib.request.Request(
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            raise EvolutionError(
                f"Evolution API HTTP {exc.code}: {body[:500]}", exc.code
            ) from exc
        except urllib.error.URLError as exc:
            raise EvolutionError(f"Evolution API inacessivel: {exc.reason}") from exc
        except TimeoutError as exc:
            raise EvolutionError("Evolution API timeout") from exc
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            return {"raw": raw}

    def send_media(
        self,
        number: str,
        image: bytes,
        caption: str = "",
        filename: str = "farol.png",
        mentioned: list[str] | None = None,
        mention_everyone: bool = False,
    ) -> Any:
        payload = {
            "number": number,
            "mediatype": "image",
            "mimetype": "image/png",
            "caption": caption,
            "media": base64.b64encode(image).decode("ascii"),
            "fileName": filename,
            "mentionsEveryOne": bool(mention_everyone),
        }
        if mentioned:
            payload["mentioned"] = list(mentioned)
        path = f"/message/sendMedia/{quote(self.instance, safe='')}"
        return self._request("POST", path, payload)

    def group_participants(self, group_jid: str) -> list[str]:
        """Numeros (somente digitos) dos participantes de um grupo."""
        path = (
            f"/group/participants/{quote(self.instance, safe='')}"
            f"?groupJid={quote(group_jid, safe='')}"
        )
        data = self._request("GET", path)
        items = data.get("participants") if isinstance(data, dict) else data
        numbers: list[str] = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            raw = str(item.get("phoneNumber") or "")
            if not raw:
                ident = str(item.get("id") or "")
                raw = ident if ident.endswith("@s.whatsapp.net") else ""
            number = raw.split("@")[0]
            if number.isdigit() and number not in numbers:
                numbers.append(number)
        return numbers
