"""Supplier-request limits shared by searches, verification and renewal."""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from typing import Iterator
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import urllib3

from backend import db
from backend.suppliers.parsers import detect_bot_challenge, detect_login_page

_current: ContextVar[tuple[str, str, float, int, str] | None] = ContextVar("supplier_request", default=None)
_slots = defaultdict(lambda: threading.BoundedSemaphore(2))


@contextmanager
def supplier_scope(
    supplier_id: str, base_url: str, timeout_sec: float, epoch: int, *, login_url: str = "",
) -> Iterator[None]:
    deadline = time.monotonic() + timeout_sec
    parent = _current.get()
    if parent and parent[0] == supplier_id:
        deadline = min(deadline, parent[2])
    token = _current.set((supplier_id, urlsplit(base_url).netloc.lower(), deadline, epoch, login_url))
    try:
        yield
    finally:
        _current.reset(token)


def retry_time(header: str | None, now: float) -> float:
    minimum = now + 900
    try:
        if header and header.strip().isdigit():
            return max(minimum, now + int(header))
        if header:
            return max(minimum, parsedate_to_datetime(header).timestamp())
    except (ValueError, TypeError, OverflowError):
        pass
    return minimum


class SupplierPaused(Exception):
    pass


def _is_login_destination(url: str, login_url: str) -> bool:
    if not login_url:
        return False
    target, login = urlsplit(url), urlsplit(login_url)
    if not target.hostname or not login.hostname or target.scheme != "https":
        return False
    if target.hostname.removeprefix("www.") != login.hostname.removeprefix("www."):
        return False
    path = target.path.lower().rstrip("/")
    controllers = parse_qs(target.query.lower()).get("controller", ())
    login_controllers = parse_qs(login.query.lower()).get("controller", ())
    login_routes = {"login", "signin", "sign-in", "connexion", "se-connecter", "authentification", "authentication"}
    return (
        bool(path and path == login.path.lower().rstrip("/") and (not login_controllers or controllers == login_controllers))
        or path.rsplit("/", 1)[-1] in login_routes
        or any(controller in login_routes for controller in controllers)
    )


class SupplierPool(urllib3.PoolManager):
    def request(self, method, url, **kwargs):
        scope = _current.get()
        if scope is None:
            return super().request(method, url, **kwargs)
        # Handle redirects here so each hop checks the pause and cookie scope.
        # Credential-bearing POST bodies must only reach their original endpoint.
        kwargs["redirect"] = False
        for hop in range(3):
            response = self._request_once(scope, method, url, kwargs)
            location = response.get_redirect_location()
            if not location:
                return response
            next_url = urljoin(url, location)
            if _is_login_destination(next_url, scope[4]):
                # The requested search or price endpoint required a fresh sign-in.
                response.status = 401
                return response
            if method.upper() not in ("GET", "HEAD") or hop == 2:
                return response
            origin, destination = urlsplit(url), urlsplit(next_url)
            if (origin.scheme, origin.netloc) != (destination.scheme, destination.netloc):
                kwargs["headers"] = {name: value for name, value in (kwargs.get("headers") or {}).items()
                                     if name.lower() not in ("authorization", "cookie", "x-xsrf-token")}
            url = next_url

    def _request_once(self, scope, method, url, kwargs):
        supplier_id, host, deadline, epoch, login_url = scope
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc.lower() != host:
            # Search indexes and product links can belong to independent sites.
            headers = dict(kwargs.get("headers") or {})
            for name in list(headers):
                if name.lower() in ("cookie", "x-xsrf-token"):
                    del headers[name]
                elif name.lower() == "authorization" and supplier_id == "mobilax" and (
                    target.scheme != "https" or target.hostname != "apiv2.mobilax.fr"
                ):
                    del headers[name]
            kwargs["headers"] = headers
        remaining = deadline - time.monotonic()
        slot = _slots[supplier_id]
        if remaining <= 0 or not slot.acquire(timeout=remaining):
            raise urllib3.exceptions.TimeoutError("Délai fournisseur dépassé")
        try:
            pause_until, current_epoch = db.supplier_traffic_state(supplier_id)
            if current_epoch != epoch:
                raise urllib3.exceptions.HTTPError("La session a changé.")
            if pause_until > time.time():
                raise SupplierPaused()
            headers = dict(kwargs.get("headers") or {})
            if headers.get("Cookie"):
                fresh = db.get_session_cookie_header(supplier_id, url)
                if fresh:
                    # Foneday can issue the initial XSRF cookie on its bootstrap response.
                    if supplier_id == "foneday" and "X-XSRF-TOKEN" in headers:
                        xsrf = next((p for p in fresh.split("; ") if p.startswith("XSRF-TOKEN=")), "")
                        if xsrf:
                            headers["X-XSRF-TOKEN"] = unquote(xsrf.partition("=")[2])
                        else:
                            initial = next((p for p in headers["Cookie"].split("; ") if p.startswith("XSRF-TOKEN=")), "")
                            if initial:
                                fresh += "; " + initial
                    headers["Cookie"] = fresh
                else:
                    headers.pop("Cookie")
                kwargs["headers"] = headers
            response = super().request(method, url, **kwargs)
            status = response.status
            retry = response.headers.get("Retry-After")
            challenge = detect_bot_challenge((response.data or b"")[:16000].decode("utf-8", errors="ignore"), status)
            if status == 403 and login_url and not retry and not challenge and detect_login_page(
                (response.data or b"").decode("utf-8", errors="replace")
            ):
                response.status = status = 401
            if status in (403, 429) or (status == 503 and retry) or challenge:
                db.pause_supplier(supplier_id, retry_time(retry, time.time()))
                raise SupplierPaused()
            if headers.get("Cookie") and "Set-Cookie" in response.headers:
                db.apply_cookie_renewals(supplier_id, url, headers["Cookie"], response.headers.getlist("Set-Cookie"), epoch)
            return response
        finally:
            slot.release()
