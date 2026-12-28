"""Minimal JSON-over-HTTP client built on the standard library.

Deliberately not 'requests': this keeps the suite installable on an air-gapped
lab machine that has nothing but a Python interpreter.
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request

from .errors import ApiError, LabUnreachable


class RestClient:
    """GET JSON from a LANforge manager."""

    def __init__(self, host: str, port: int = 8080, timeout: float = 15.0):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)

    @property
    def base(self) -> str:
        return f"http://{self.host}:{self.port}"

    def url_for(self, path: str, params: dict | None = None) -> str:
        url = f"{self.base}/{path.lstrip('/')}"
        if params:
            # quote_via=quote keeps spaces as %20; LANforge column names such as
            # "dhcp (ms)" contain spaces and must not become '+'.
            url += "?" + urllib.parse.urlencode(
                params, quote_via=urllib.parse.quote
            )
        return url

    def get_json(self, path: str, params: dict | None = None) -> dict:
        url = self.url_for(path, params)
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            # Keep the body. LANforge puts the actionable part of a 4xx in
            # there -- a bad 'fields' query answers with the list of real
            # column names -- and discarding it turned a useful reply into a
            # bare "HTTP 400".
            try:
                detail = exc.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
            err = ApiError(f"HTTP {exc.code} from {url}")
            err.status, err.body, err.url = exc.code, detail, url
            raise err from exc
        except (urllib.error.URLError, socket.timeout, OSError) as exc:
            # Treated as ENV, not product failure.
            raise LabUnreachable(
                f"Cannot reach LANforge at {self.base} ({exc}). "
                f"Check the manager is up and this host can route to it."
            ) from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ApiError(f"Non-JSON reply from {url}: {raw[:200]!r}") from exc

        self._raise_on_error_list(url, data)
        return data

    @staticmethod
    def _raise_on_error_list(url: str, data: dict) -> None:
        """LANforge reports bad column names in 'error_list' with HTTP 200.

        It helpfully includes every valid column, so surface that verbatim --
        it is the fastest way to fix a typo'd field name.
        """
        errors = data.get("error_list") or []
        if errors:
            raise ApiError(f"{url}\n  " + "\n  ".join(str(e) for e in errors))
