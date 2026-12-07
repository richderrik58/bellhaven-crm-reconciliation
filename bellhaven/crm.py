"""A thin client for the CRM API. Every read and write goes through here."""
import requests
from . import config


class CRM:
    def __init__(self, token: str | None = None):
        self.s = requests.Session()
        self.s.headers["Authorization"] = "Bearer " + (token or config.load_token())

    def _call(self, method: str, path: str, **kw):
        r = self.s.request(method, config.API_BASE + path, timeout=30, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path} failed ({r.status_code}): {r.text[:300]}")
        return r.json()

    def _all(self, path: str, params: dict | None = None) -> list[dict]:
        rows, page = [], 1
        while True:
            d = self._call("GET", path, params={**(params or {}), "page": page, "page_size": 100})
            rows += d["data"]
            if not d["data"] or len(rows) >= d["total"]:
                return rows
            page += 1

    def accounts(self) -> list[dict]:
        return self._all("/accounts")

    def contacts(self) -> list[dict]:
        return self._all("/contacts")

    def account(self, account_id: str) -> dict:
        d = self._call("GET", f"/accounts/{account_id}")
        return d.get("data", d)

    def update_account(self, account_id: str, fields: dict) -> dict:
        return self._call("PATCH", f"/accounts/{account_id}", json=fields)

    def create_account(self, fields: dict) -> dict:
        d = self._call("POST", "/accounts", json=fields)
        return d.get("data", d)

    def update_contact(self, contact_id: str, fields: dict) -> dict:
        return self._call("PATCH", f"/contacts/{contact_id}", json=fields)

    def create_contact(self, fields: dict) -> dict:
        d = self._call("POST", "/contacts", json=fields)
        return d.get("data", d)
