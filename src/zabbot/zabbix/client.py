"""Thin client for the Zabbix JSON-RPC API."""

from __future__ import annotations

import itertools
from typing import Any

import httpx


class ZabbixError(RuntimeError):
    """Raised when Zabbix returns a JSON-RPC error."""

    def __init__(self, code: int | None, message: str, data: str | None = None) -> None:
        self.code = code
        self.data = data
        super().__init__(f"Zabbix error {code}: {message}" + (f" ({data})" if data else ""))


class ZabbixClient:
    """Minimal JSON-RPC 2.0 client.

    Auth strategy:
      * API token -> sent as ``Authorization: Bearer`` (Zabbix 6.4+);
      * login/password -> ``user.login`` session token, sent the same way.
    """

    def __init__(
        self,
        url: str,
        *,
        token: str | None = None,
        user: str | None = None,
        password: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        self._endpoint = url.rstrip("/") + "/api_jsonrpc.php"
        self._token = token
        self._user = user
        self._password = password
        self._session_token: str | None = None
        self._http = httpx.Client(timeout=timeout)
        self._ids = itertools.count(1)

    # --- lifecycle -------------------------------------------------

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ZabbixClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- auth ------------------------------------------------------

    @property
    def _auth_token(self) -> str | None:
        return self._token or self._session_token

    def login(self) -> None:
        if not (self._user and self._password):
            raise ZabbixError(None, "no API token and no user/password provided")
        self._session_token = self.call(
            "user.login",
            {"username": self._user, "password": self._password},
            authed=False,
        )

    def _ensure_auth(self) -> None:
        if self._auth_token is None:
            self.login()

    # --- transport -------------------------------------------------

    def call(self, method: str, params: dict[str, Any] | None = None, *, authed: bool = True) -> Any:
        headers = {"Content-Type": "application/json-rpc"}
        if authed:
            self._ensure_auth()
            headers["Authorization"] = f"Bearer {self._auth_token}"

        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {},
            "id": next(self._ids),
        }

        response = self._http.post(self._endpoint, json=payload, headers=headers)
        response.raise_for_status()
        body = response.json()

        if "error" in body:
            err = body["error"]
            raise ZabbixError(err.get("code"), err.get("message", "unknown"), err.get("data"))
        return body["result"]

    # --- convenience -----------------------------------------------

    def version(self) -> str:
        return self.call("apiinfo.version", authed=False)

    def hosts(self) -> list[dict[str, Any]]:
        return self.call(
            "host.get",
            {"output": ["hostid", "host", "name", "status"]},
        )

    def problems(self) -> list[dict[str, Any]]:
        return self.call(
            "problem.get",
            {
                "output": ["eventid", "name", "severity", "clock"],
                "recent": True,
                "sortfield": ["eventid"],
                "sortorder": "DESC",
            },
        )
