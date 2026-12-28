"""Authenticated session against the Interop WebGUI (Django, default :5454).

This is the ACTION half of the suite. Unlike the LANforge REST layer it needs
a login, holds a session cookie, and sends CSRF tokens on every POST.

Still standard library only: urllib + http.cookiejar, no 'requests'.

Credentials are never hard-coded here. They come from config/secrets.yaml via
the config layer, and are never written to logs or exception messages.
"""

from __future__ import annotations

import http.cookiejar
import re
import urllib.error
import urllib.parse
import urllib.request

from .errors import ApiError, LabUnreachable

_CSRF_INPUT = re.compile(
    r'name=["\']csrfmiddlewaretoken["\']\s+value=["\']([^"\']+)["\']')
_CSRF_INPUT_ALT = re.compile(
    r'value=["\']([^"\']+)["\']\s+name=["\']csrfmiddlewaretoken["\']')


class WebGui:
    """A logged-in Interop WebGUI session."""

    def __init__(self, host: str, port: int = 5454, timeout: float = 30.0,
                 app: str = "Interop"):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self.app = app
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))
        self._logged_in = False

    @property
    def base(self) -> str:
        return f"http://{self.host}:{self.port}"

    def url(self, path: str) -> str:
        return f"{self.base}/{str(path).lstrip('/')}"

    # -- low level ---------------------------------------------------------

    def _open(self, req: urllib.request.Request):
        try:
            return self.opener.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            # Return the error body: Django often explains itself in it.
            return exc
        except (urllib.error.URLError, OSError) as exc:
            raise LabUnreachable(
                f"Cannot reach the Interop WebGUI at {self.base} ({exc})."
            ) from exc

    def get(self, path: str) -> tuple:
        """GET a path. Returns (status, body_text, final_url)."""
        req = urllib.request.Request(self.url(path), headers=self._headers())
        resp = self._open(req)
        body = resp.read().decode("utf-8", errors="replace")
        return getattr(resp, "status", resp.code), body, resp.geturl()

    def post(self, path: str, data: dict, referer: str | None = None) -> tuple:
        """POST form data with a fresh CSRF token. Returns (status, body, url)."""
        token = self.csrf_token or self.fetch_csrf(referer or path)
        payload = dict(data)
        payload.setdefault("csrfmiddlewaretoken", token)
        encoded = urllib.parse.urlencode(payload).encode("utf-8")
        headers = self._headers()
        headers.update({
            "Content-Type": "application/x-www-form-urlencoded",
            "X-CSRFToken": token or "",
            "Referer": self.url(referer or path),
        })
        req = urllib.request.Request(self.url(path), data=encoded, headers=headers)
        resp = self._open(req)
        body = resp.read().decode("utf-8", errors="replace")
        return getattr(resp, "status", resp.code), body, resp.geturl()

    def _headers(self) -> dict:
        return {
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "en",
        }

    @property
    def csrf_token(self) -> str | None:
        for cookie in self.jar:
            if cookie.name == "csrftoken":
                return cookie.value
        return None

    def fetch_csrf(self, path: str = "/") -> str | None:
        """Load a page so Django issues a csrftoken cookie."""
        _, body, _ = self.get(path)
        if self.csrf_token:
            return self.csrf_token
        match = _CSRF_INPUT.search(body) or _CSRF_INPUT_ALT.search(body)
        return match.group(1) if match else None

    # -- session -----------------------------------------------------------

    def login(self, email: str, password: str) -> bool:
        """Sign in.

        The login form posts to '/' and also requires an application choice
        (Interop | DFS | CHAMBER); without it the page's own onsubmit handler
        blocks submission.

        Raises ApiError on rejection. The password never appears in the message.
        """
        token = self.fetch_csrf("/")
        if not token:
            raise ApiError(
                f"No CSRF token from {self.base}/ -- the login page did not "
                f"look like the expected Django form.")

        status, body, final = self.post("/", {
            "csrfmiddlewaretoken": token,
            "type": self.app,
            "email": email,
            "password": password,
        }, referer="/")

        self._logged_in = self._looks_logged_in(status, body, final)
        if not self._logged_in:
            hint = self._failure_hint(body)
            raise ApiError(
                f"Interop WebGUI rejected the login for {email!r} "
                f"(HTTP {status}, landed on {final}). {hint}")
        return True

    @staticmethod
    def _looks_logged_in(status: int, body: str, final_url: str) -> bool:
        if status >= 400:
            return False
        low = body.lower()
        # Still showing the sign-in form means the POST did not take.
        if 'name="password"' in low and "sign in" in low:
            return False
        markers = ("device manager", "active user", "logout", "interop_ui",
                   "enter lanforge ip")
        return any(m in low for m in markers)

    @staticmethod
    def _failure_hint(body: str) -> str:
        for pattern in (r'class="[^"]*error[^"]*"[^>]*>\s*([^<]{3,160})',
                        r"<p[^>]*error[^>]*>\s*([^<]{3,160})"):
            match = re.search(pattern, body, re.I)
            if match:
                return "Server said: " + " ".join(match.group(1).split())
        return "Check webgui_user / webgui_password in config/secrets.yaml."

    @property
    def logged_in(self) -> bool:
        return self._logged_in

    def connect_manager(self, manager_ip: str) -> tuple:
        """The WebGUI needs to be pointed at a LANforge IP before Device
        Manager populates. Mirrors typing the IP and pressing Connect."""
        return self.post("/", {"ip": manager_ip}, referer="/")


def from_config(cfg) -> WebGui:
    """Build a WebGui from the loaded configuration."""
    return WebGui(
        cfg.require("lab.manager"),
        cfg.get("lab.webgui_port", 5454),
        cfg.get("lab.timeout_s", 30),
    )
