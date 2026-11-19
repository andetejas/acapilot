"""Azure access: ARM, Resource Graph, log streaming, az CLI fallback."""
from __future__ import annotations

import base64
import json
import os
import random
import re
import shutil
import ssl
import subprocess
import threading
import time
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import requests
import truststore
from requests.adapters import HTTPAdapter

from . import loganalytics as la
from .constants import API, APPS_QUERY, ARM  # noqa: F401
from .debug import log_call
from .models import AppInfo
from .util import _p


class AzureError(Exception):
    pass


class _SystemTrustAdapter(HTTPAdapter):
    """Use OS-managed roots (including enterprise AVD roots) for HTTPS requests."""

    def __init__(self, *args, **kwargs) -> None:
        self._ssl_context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        super().__init__(*args, **kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs) -> None:
        pool_kwargs["ssl_context"] = self._ssl_context
        super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        proxy_kwargs["ssl_context"] = self._ssl_context
        return super().proxy_manager_for(proxy, **proxy_kwargs)


class AdaptiveGate:
    """Limits concurrent Azure calls. Halves the limit on throttling (429), grows it back slowly on success."""

    GROW_AFTER = 20  # successful calls before one more parallel slot is allowed again

    def __init__(self, limit: int) -> None:
        self.max = max(1, min(int(limit), 32))
        self.limit = self.max
        self.active = 0
        self._ok = 0
        self._cond = threading.Condition()

    def __enter__(self):
        with self._cond:
            while self.active >= self.limit:
                self._cond.wait()
            self.active += 1
        return self

    def __exit__(self, *exc) -> None:
        with self._cond:
            self.active -= 1
            self._cond.notify()

    def throttled(self) -> None:
        with self._cond:
            self.limit, self._ok = max(1, self.limit // 2), 0

    def succeeded(self) -> None:
        with self._cond:
            self._ok += 1
            if self._ok >= self.GROW_AFTER and self.limit < self.max:
                self.limit, self._ok = self.limit + 1, 0
                self._cond.notify()


class _MissingTable(AzureError):
    """Log Analytics: the table (form) asked for does not exist in the workspace."""


class ThrottledError(AzureError):
    """Azure kept answering 429 Too Many Requests after every retry."""


class AuthExpiredError(AzureError):
    """The Azure CLI sign-in is missing or expired: nothing works until the user signs in again."""


class CliMissingError(AzureError):
    """The Azure CLI (az) is not installed or not on PATH."""


class AzureWriteUncertain(AzureError):
    """A write (POST/PATCH/PUT/DELETE) may have reached Azure but its answer was lost: it may have been applied."""


WRITE_UNCERTAIN = "It may have been applied - re-read before trying again."


SIGN_IN_AGAIN = "Your Azure sign-in has expired or is missing. Press L in acapilot (or run 'acapilot --login')."
_EXPIRED = re.compile(r"az login|AADSTS\d+|refresh token.{0,40}expired|expired.{0,40}token|interaction[_ ]required|"
                      r"ExpiredAuthenticationToken|InvalidAuthenticationToken|not logged in|no subscriptions? found|"
                      r"please run .?az login|Please login|MFA|multi-factor", re.I)
_CLI_MISSING = re.compile(r"Azure CLI not found|'az' is not recognized|az: (command )?not found|No such file.{0,40}az",
                          re.I)


def auth_problem(text: str) -> str:
    """'cli-missing', 'expired' or '' for an error message from AzureCliCredential or ARM."""
    text = text or ""
    if _CLI_MISSING.search(text):
        return "cli-missing"
    if _EXPIRED.search(text):
        return "expired"
    return ""


_ACCESS_PROBLEM = re.compile(r"Authoriz|Forbidden|\b403\b|SubscriptionNotFound|InvalidSubscription|"
                             r"subscription.{0,60}(not found|disabled|could not be found|access)|does not have access",
                             re.I)


def graph_resilient(az, query: str, subscription_ids: list[str], workers: int = 4) -> tuple[list[dict], dict]:
    """Resource Graph over all subscriptions; when that fails, ask each subscription on its own.

    One subscription you lost access to (or that is disabled) must not hide the apps of all the others.
    Returns (rows, {subscription id: error}). Throttling, sign-in and network errors are raised as they are,
    because asking each subscription separately would only make them worse.
    """
    try:
        return az.graph(query, subscription_ids), {}
    except (ThrottledError, AuthExpiredError, CliMissingError):
        raise
    except AzureError as exc:
        # Only an access problem is worth asking subscription by subscription; a bad query fails everywhere.
        if len(subscription_ids) < 2 or not _ACCESS_PROBLEM.search(str(exc)):
            raise
        first = exc

    from concurrent.futures import ThreadPoolExecutor

    def one(sub: str):
        try:
            return sub, az.graph(query, [sub]), ""
        except (ThrottledError, AuthExpiredError, CliMissingError):
            raise
        except AzureError as exc:
            return sub, [], str(exc)

    rows, failed = [], {}
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(subscription_ids)))) as pool:
        for sub, sub_rows, error in pool.map(one, subscription_ids):
            rows.extend(sub_rows)
            if error:
                failed[sub] = error
    if len(failed) == len(subscription_ids):
        raise first
    return rows, failed


# Headers where ARM reports how many reads are left before throttling starts.
ARM_QUOTA_HEADERS = ("x-ms-ratelimit-remaining-subscription-reads", "x-ms-ratelimit-remaining-tenant-reads")
QUOTA_LOW = 25  # below this many remaining ARM reads, slow down before Azure starts refusing
# Resource Graph has its own, much smaller quota: 15 queries per 5-second window per user. It reports what is left
# in x-ms-user-quota-remaining and when the window resets in x-ms-user-quota-resets-after (hh:mm:ss).
GRAPH_QUOTA_HEADER, GRAPH_RESET_HEADER = "x-ms-user-quota-remaining", "x-ms-user-quota-resets-after"


def _seconds(hhmmss: str | None) -> float:
    try:
        h, m, s = (float(x) for x in str(hhmmss).split(":"))
        return h * 3600 + m * 60 + s
    except (TypeError, ValueError):
        return 0.0


def _error_text(resp) -> str:
    try:
        err = resp.json().get("error", {})
        return f"{resp.status_code} {err.get('code', '')}: {err.get('message', '')}".strip()
    except ValueError:
        return f"{resp.status_code}: {resp.text[:200]}"


class AzureClient:
    """Talks to ARM / Resource Graph / ACA log stream using your `az login` session."""

    MAX_PAGES = 1000
    MAX_ROWS = 100_000

    def __init__(self, ca_bundle: str | None = None, max_concurrency: int = 4) -> None:
        from azure.identity import AzureCliCredential
        self._cred = AzureCliCredential(process_timeout=60)
        self._token = None
        self._lock = threading.Lock()
        self._subscriptions_lock = threading.Lock()
        self._subscriptions_cache: tuple[float, list[dict]] | None = None
        self._request_gate = AdaptiveGate(max_concurrency)
        self._cooldown_lock = threading.Lock()
        self._throttle_until = 0.0
        self.ca_bundle = ca_bundle
        self._http = requests.Session()
        self._http.mount("https://", _SystemTrustAdapter())
        if ca_bundle:
            self._http.verify = ca_bundle
        self.calls = 0        # for the header, so you can see how hard we hit ARM
        self.throttled = 0

    AUTH_RETRY_SECONDS = 30  # after a failed sign-in check, do not start the Azure CLI again for this long

    def _auth(self) -> dict:
        with self._lock:
            if self._token is None or self._token.expires_on - 300 < time.time():
                failed = getattr(self, "_auth_failure", None)
                if failed and time.monotonic() - failed[0] < self.AUTH_RETRY_SECONDS:
                    raise failed[1]   # every call would fail the same way: answer at once, no az process
                try:
                    self._token = self._cred.get_token(f"{ARM}/.default")
                except Exception as exc:
                    kind = auth_problem(str(exc))
                    if kind == "cli-missing":
                        error: AzureError = CliMissingError("The Azure CLI (az) was not found. Install it from "
                                                            "https://aka.ms/installazurecliwindows, then sign in.")
                    elif kind == "expired":
                        error = AuthExpiredError(SIGN_IN_AGAIN)
                    else:
                        error = AzureError(f"No Azure CLI token, run 'az login' ({exc})")
                    self._auth_failure = (time.monotonic(), error)
                    raise error from exc
                self._auth_failure = None
            return {"Authorization": "Bearer " + self._token.token}

    def reset_auth(self) -> None:
        """After signing in again: forget the old token and the remembered failure."""
        with self._lock:
            self._token, self._auth_failure = None, None

    RETRY_CODES = (429, 500, 502, 503, 504)

    def _retry_after(self, response, attempt: int) -> float:
        """Return a bounded server-directed delay, with jitter to avoid retry herds."""
        headers = getattr(response, "headers", None) or {}
        retry_ms = headers.get("x-ms-retry-after-ms")
        raw = headers.get("Retry-After") or retry_ms
        wait = 0.0
        if raw:
            try:
                wait = float(raw) / (1000 if retry_ms and raw == retry_ms else 1)
            except ValueError:
                try:
                    wait = max(0.0, parsedate_to_datetime(raw).timestamp() - time.time())
                except (TypeError, ValueError, OverflowError):
                    wait = 0.0
        if not wait:
            wait = min(2 ** attempt, 20)
        return min(wait, 60.0) + random.uniform(0.0, 0.25)

    def _ensure_throttle_state(self) -> None:
        if not hasattr(self, "_request_gate"):
            self._request_gate = AdaptiveGate(4)
        if not hasattr(self, "_cooldown_lock"):
            self._cooldown_lock = threading.Lock()
        if not hasattr(self, "_throttle_until"):
            self._throttle_until = 0.0
        if not hasattr(self, "last_throttled"):
            self.last_throttled = 0.0

    def throttled_recently(self, window: float = 120.0) -> bool:
        """True when Azure answered 429, or the read quota ran low, within the last `window` seconds."""
        self._ensure_throttle_state()
        return bool(self.last_throttled) and time.monotonic() - self.last_throttled < window

    def _note_quota(self, resp) -> None:
        """Pause calls briefly when Azure says a quota is nearly used up, before it starts answering 429.

        This is normal pacing, not throttling: it never sets last_throttled (only a real 429 does).
        """
        headers = getattr(resp, "headers", None) or {}
        pause = 0.0
        remaining = []
        for name in ARM_QUOTA_HEADERS:
            try:
                remaining.append(int(headers.get(name)))
            except (TypeError, ValueError):
                pass
        if remaining and min(remaining) < QUOTA_LOW:
            pause = min(1.0 + (QUOTA_LOW - min(remaining)) * 0.4, 10.0)
        try:
            graph_left = int(headers.get(GRAPH_QUOTA_HEADER))
        except (TypeError, ValueError):
            graph_left = None
        if graph_left is not None and graph_left <= 1:  # window used up: wait for it to reset
            pause = max(pause, min(_seconds(headers.get(GRAPH_RESET_HEADER)) or 1.0, 5.0))
        if pause:
            with self._cooldown_lock:
                self._throttle_until = max(self._throttle_until, time.monotonic() + pause)

    def _throttle_pause(self) -> None:
        self._ensure_throttle_state()
        with self._cooldown_lock:
            wait = max(0.0, self._throttle_until - time.monotonic())
        if wait:
            time.sleep(min(wait, 60.0))

    WRITE_METHODS = ("POST", "PATCH", "PUT", "DELETE")
    READ_TIMEOUT = (8, 20)
    WRITE_TIMEOUT = (8, 60)   # a write can take a while before ARM answers; never cut it short and resend it

    def _call(self, method: str, url: str, retries: int = 3, idempotent: bool | None = None, **kw):
        """Call ARM with bounded concurrency and coordinated throttling backoff.

        Reads (GET, and POSTs that only read such as Resource Graph queries: idempotent=True) are retried on network
        errors and 5xx. Writes are not: a write whose answer was lost may already have been applied, so it is
        retried only on 429 and on 503 with Retry-After, where ARM guarantees nothing was changed. Otherwise a write
        that may have reached Azure raises AzureWriteUncertain.
        """
        if idempotent is None:
            idempotent = method.upper() not in self.WRITE_METHODS
        kw.setdefault("timeout", self.READ_TIMEOUT if idempotent else self.WRITE_TIMEOUT)
        self._ensure_throttle_state()
        last: Exception | None = None
        for attempt in range(retries + 1):
            self._throttle_pause()
            delay = 0.0
            with self._request_gate:
                self._throttle_pause()
                self.calls += 1
                started = time.time()
                try:
                    resp = self._http.request(method, url, headers=self._auth(), **kw)
                except requests.RequestException as exc:
                    log_call(method, url, "network-error", time.time() - started)
                    if not idempotent:
                        # A failed connect or TLS handshake never sent the request; anything later might have.
                        if isinstance(exc, (requests.exceptions.ConnectTimeout, requests.exceptions.SSLError)):
                            raise AzureError(f"Network error, nothing was sent: {exc}") from exc
                        raise AzureWriteUncertain(f"Network error during {method}: {exc}. {WRITE_UNCERTAIN}") \
                            from exc
                    last = AzureError(f"Network error: {exc}")
                else:
                    log_call(method, url, resp.status_code, time.time() - started,
                             resp.headers.get("x-ms-request-id", ""))
                    self._note_quota(resp)
                    status = resp.status_code
                    if status == 429:
                        self.throttled += 1
                        self.last_throttled = time.monotonic()
                        self._request_gate.throttled()   # fewer parallel calls until Azure recovers
                    retry = status in self.RETRY_CODES if idempotent else (
                        status == 429 or (status == 503 and bool(resp.headers.get("Retry-After"))))
                    if retry and attempt < retries:
                        if status == 429 or not idempotent:
                            delay = self._retry_after(resp, attempt)
                            with self._cooldown_lock:
                                self._throttle_until = max(self._throttle_until, time.monotonic() + delay)
                        else:
                            delay = min(2 ** attempt, 8) + random.uniform(0.0, 0.25)
                    elif status == 401:
                        with self._lock:
                            self._token = None   # the next call asks the Azure CLI for a fresh token
                        text = _error_text(resp)
                        raise AuthExpiredError(SIGN_IN_AGAIN if auth_problem(text) else text)
                    elif status >= 500 and not idempotent and not retry:
                        raise AzureWriteUncertain(f"{_error_text(resp)}. {WRITE_UNCERTAIN}")
                    elif status >= 400:
                        raise (ThrottledError if status == 429 else AzureError)(_error_text(resp))
                    else:
                        self._request_gate.succeeded()
                        return resp
            if attempt < retries:
                # Sleep after leaving the gate so a request that is backing off does not hold a slot.
                time.sleep(delay or (min(2 ** attempt, 8) + random.uniform(0.0, 0.25)))
        raise last or AzureError("request failed")

    def _list(self, path: str, api: str = API) -> list:
        url, out = f"{ARM}{path}?api-version={api}", []
        seen: set[str] = set()
        while url and len(seen) < self.MAX_PAGES:
            if url in seen:
                raise AzureError("Azure returned a repeated pagination link")
            seen.add(url)
            data = self._call("GET", url).json()
            out.extend(data.get("value", []))
            if len(out) > self.MAX_ROWS:
                raise AzureError(f"Azure response exceeded {self.MAX_ROWS:,} rows")
            url = data.get("nextLink")
        if url:
            raise AzureError(f"Azure response exceeded {self.MAX_PAGES:,} pages")
        return out

    def identity(self) -> str:
        """Signed-in user, read from the token claims (no extra call)."""
        try:
            claims = self._auth()["Authorization"].split()[1].split(".")[1]
            data = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
            return data.get("upn") or data.get("unique_name") or data.get("appid") or "-"
        except Exception:
            return "-"

    def identity_key(self) -> str:
        """Stable per-tenant cache identity; unlike the display name, it distinguishes guest tenants."""
        try:
            claims = self._auth()["Authorization"].split()[1].split(".")[1]
            data = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
            tenant, principal = data.get("tid"), data.get("oid") or data.get("upn") or data.get("appid")
            return f"{tenant}:{principal}" if tenant and principal else "-"
        except Exception:
            return "-"

    def subscriptions(self, max_age: float = 60.0) -> list[dict]:
        """Return enabled subscriptions, avoiding duplicate concurrent ARM calls."""
        now = time.monotonic()
        with self._subscriptions_lock:
            cached = self._subscriptions_cache
            if cached and now - cached[0] < max_age:
                return cached[1]
            subscriptions = [s for s in self._list("/subscriptions", "2022-12-01")
                             if s.get("state") == "Enabled"]
            self._subscriptions_cache = (time.monotonic(), subscriptions)
            return subscriptions

    def resource_groups(self, subscription_id: str) -> list[str]:
        """Return resource-group names visible in one subscription."""
        return [group.get("name", "") for group in self._list(
            f"/subscriptions/{subscription_id}/resourceGroups", "2021-04-01"
        ) if group.get("name")]

    def graph(self, query: str, subscription_ids: list[str]) -> list[dict]:
        rows, skip = [], None
        seen: set[str] = set()
        for _ in range(self.MAX_PAGES):
            options = {"resultFormat": "objectArray", "$top": 1000}
            if skip:
                if skip in seen:
                    raise AzureError("Azure returned a repeated Resource Graph continuation token")
                seen.add(skip)
                options["$skipToken"] = skip
            data = self._call(
                "POST", f"{ARM}/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01", idempotent=True,
                json={"subscriptions": subscription_ids, "query": query, "options": options}).json()
            rows.extend(data.get("data", []))
            if len(rows) > self.MAX_ROWS:
                raise AzureError(f"Resource Graph response exceeded {self.MAX_ROWS:,} rows")
            skip = data.get("$skipToken")
            if not skip:
                return rows
        raise AzureError(f"Resource Graph response exceeded {self.MAX_PAGES:,} pages")

    def revisions(self, app_id: str) -> list:
        return self._list(f"{app_id}/revisions")

    def replicas(self, app_id: str, revision: str) -> list:
        return self._list(f"{app_id}/revisions/{revision}/replicas")

    def restart_revision(self, app_id: str, revision: str) -> None:
        self._call("POST", f"{ARM}{app_id}/revisions/{revision}/restart?api-version={API}")

    def start_app(self, app_id: str) -> None:
        """Start a stopped container app (Start-AzContainerApp)."""
        self._call("POST", f"{ARM}{app_id}/start?api-version={API}")

    def stop_app(self, app_id: str) -> None:
        """Stop a running container app: replicas go to zero, the configuration is kept (Stop-AzContainerApp)."""
        self._call("POST", f"{ARM}{app_id}/stop?api-version={API}")

    def set_env(self, app_id: str, container: str, env: list[dict],
                expected_containers: list[dict] | None = None) -> None:
        """Replace one container's env list. A merge patch replaces arrays whole, so the full containers array is
        read, changed and sent back; Azure then creates a new revision.

        expected_containers: the containers array the user's edit was based on. When the fresh read differs,
        someone changed the app in Azure meanwhile and nothing is sent (AzureError "Changed in Azure meanwhile").
        """
        import copy

        from .envedit import EnvEditError, find_container
        containers = ((self.app(app_id).get("properties") or {}).get("template") or {}).get("containers") or []
        if expected_containers is not None and containers != expected_containers:
            raise AzureError("Changed in Azure meanwhile: the app's containers were changed after you opened the "
                             "editor. Reload and make the change again.")
        containers = copy.deepcopy(containers)
        try:
            find_container(containers, container)["env"] = env
        except EnvEditError as exc:
            raise AzureError(str(exc)) from exc
        # revisionSuffix: None. The PATCH is a JSON merge patch, so a template without revisionSuffix keeps the one
        # stored on the app (for example "v2" from a deployment). Revision names must be unique, so the new revision
        # "<app>--v2" would collide with the existing one and the update fails. null removes the stored suffix and
        # Azure generates a fresh, unique revision name. This is what `az containerapp update` sends when no
        # --revision-suffix is given ("Fix bug with revisionSuffix when containers are added"):
        # https://github.com/Azure/azure-cli-extensions/blob/main/src/containerapp/azext_containerapp/containerapp_decorator.py
        # An empty string is not used: it breaks the documented suffix rules (must start with a letter), see
        # https://learn.microsoft.com/azure/container-apps/revisions
        self._call("PATCH", f"{ARM}{app_id}?api-version={API}",
                   json={"properties": {"template": {"containers": containers, "revisionSuffix": None}}})

    def app(self, app_id: str) -> dict:
        return self._call("GET", f"{ARM}{app_id}?api-version={API}").json()

    def list_secrets(self, app_id: str) -> dict[str, str]:
        data = self._call("POST", f"{ARM}{app_id}/listSecrets?api-version={API}", idempotent=True).json()
        return {x.get("name"): x.get("value") or "" for x in data.get("value", [])}

    # ---- log streaming -------------------------------------------------------------
    # Tried in order until one works:
    #   1. the logStreamEndpoint Azure publishes on the replica's container
    #   2. the URL built from the live app's eventStreamEndpoint (what az CLI does)
    #   3. Log Analytics over our own HTTPS session (works behind a proxy, 2-5 minutes late)
    #   4. `az containerapp logs show --follow` as a background process
    log_mode = "auto"  # auto | rest | la | az

    def log_stream(self, app: AppInfo, revision: str, replica: str, container: str,
                   tail: int = 200, on_status=None):
        """Returns (line iterator, close function, source description)."""
        status = on_status or (lambda msg: None)
        errors: list[str] = []
        if self.log_mode in ("auto", "rest"):
            try:
                token = self._log_token(app.id)
                for label, url, fmt in self._log_urls(app, revision, replica, container):
                    try:
                        lines, close = self._open_rest_stream(
                            self._http, url, token, container, tail, fmt
                        )
                        return lines, close, label
                    except AzureError as exc:
                        errors.append(f"{label}: {exc}")
                        if "TLS certificate verification failed" not in str(exc):
                            status(f"{label} failed: {exc}")
                if any("TLS certificate verification failed" in error for error in errors):
                    status("REST TLS trust failed; az fallback also needs a trusted CA bundle (see acapilot doctor)")
            except AzureError as exc:
                errors.append(f"auth token: {exc}")
                status(f"could not get log stream token: {exc}")
        if self.log_mode in ("auto", "la"):
            try:
                lines, close = self._la_stream("console", app, revision, replica, container, tail, status)
                return lines, close, la.LABEL
            except AzureError as exc:
                errors.append(f"Log Analytics: {exc}")
                status(f"Log Analytics unavailable: {exc}")
        if self.log_mode in ("auto", "az"):
            status("trying az containerapp logs show…")
            try:
                lines, close = self._az_stream(app, revision, replica, container, tail)
                return lines, close, "az CLI"
            except AzureError as exc:
                errors.append(f"az CLI: {exc}")
        if any("certificate" in error.lower() or "ssl" in error.lower() for error in errors):
            raise AzureError("TLS certificate verification failed. Run `acapilot doctor`; on Windows, run "
                             "`acapilot fix-certs` (one command; certificate checks stay on).")
        raise AzureError(" | ".join(errors) or "no log source available")

    def system_stream(self, app: AppInfo, tail: int = 50, on_status=None):
        """Follow Azure's system events for an app (scaling, image pulls, probes, restarts).

        Returns (line iterator, close function, source description), like log_stream.
        """
        status = on_status or (lambda msg: None)
        errors: list[str] = []
        if self.log_mode in ("auto", "rest"):
            try:
                token = self._log_token(app.id)
                for label, url in self._event_urls(app):
                    try:
                        lines, close = self._open_rest_stream(self._http, url, token, "", tail, "json")
                        return lines, close, label
                    except AzureError as exc:
                        errors.append(f"{label}: {exc}")
            except AzureError as exc:
                errors.append(f"auth token: {exc}")
        if self.log_mode in ("auto", "la"):
            try:
                lines, close = self._la_stream("system", app, "", "", "", tail, status)
                return lines, close, la.LABEL
            except AzureError as exc:
                errors.append(f"Log Analytics: {exc}")
                status(f"Log Analytics unavailable: {exc}")
        if self.log_mode in ("auto", "az"):
            status("system events: trying az containerapp logs show --type system…")
            try:
                lines, close = self._az_stream(app, "", "", "", tail, kind="system")
                return lines, close, "az CLI (system)"
            except AzureError as exc:
                errors.append(f"az CLI: {exc}")
        if any("certificate" in error.lower() or "ssl" in error.lower() for error in errors):
            raise AzureError("TLS certificate verification failed. Run `acapilot doctor`; on Windows, run "
                             "`acapilot fix-certs` (one command; certificate checks stay on).")
        raise AzureError(" | ".join(errors) or "no system event source available")

    # ---- one-off reads (no follow) for the diagnosis screen ----------------------------
    def recent_logs(self, app: AppInfo, kind: str = "system", revision: str = "", replica: str = "",
                    container: str = "", tail: int = 100, max_lines: int = 400) -> list[str]:
        """Last lines of system events (kind="system") or container output (kind="console"), without following.

        Uses the same sources as log_stream: REST first, then `az containerapp logs show --follow false`.
        """
        errors: list[str] = []
        if self.log_mode in ("auto", "rest"):
            try:
                token = self._log_token(app.id)
                if kind == "system":
                    urls = self._event_urls(app)
                else:
                    urls = [(label, url) for label, url, _ in self._log_urls(app, revision, replica, container)]
                for label, url in urls:
                    sep = "&" if "?" in url else "?"
                    try:
                        lines, close = self._open_rest_stream(self._http, f"{url}{sep}follow=false", token,
                                                              container, tail, "json")
                    except AzureError as exc:
                        errors.append(f"{label}: {exc}")
                        continue
                    try:
                        out = []
                        for line in lines:
                            out.append(line)
                            if len(out) >= max_lines:
                                break
                        return out
                    finally:
                        close()
            except AzureError as exc:
                errors.append(f"auth token: {exc}")
        if self.log_mode in ("auto", "la"):
            try:
                return self._la_recent(app, kind, revision, replica, container, tail, max_lines)
            except AzureError as exc:
                errors.append(f"Log Analytics: {exc}")
        if self.log_mode in ("auto", "az"):
            try:
                return self._az_recent(app, kind, revision, replica, container, tail, max_lines)
            except AzureError as exc:
                errors.append(f"az CLI: {exc}")
        raise AzureError(" | ".join(errors) or "no log source available")

    def log_tails(self, app: AppInfo, targets: list[tuple[str, str, str, str]], tail: int = 300,
                  max_lines: int = 400, workers: int = 4) -> tuple[dict, dict]:
        """Last lines of several containers at once, for the investigation.

        targets: (revision, replica, container, logStreamEndpoint) - the endpoint comes from the replica list the
        caller already read, so this costs one auth-token call in total instead of three calls per replica.
        Returns ({(revision, replica, container): [raw lines]}, {same key: error text}).
        """
        from concurrent.futures import ThreadPoolExecutor

        token, token_error = "", ""
        if self.log_mode in ("auto", "rest") and any(t[3] for t in targets):  # one token for all replicas
            try:
                token = self._log_token(app.id)
            except AzureError as exc:
                token_error = f"auth token: {exc}"

        def one(target):
            rev, rep, cname, endpoint = target
            problems = [token_error] if token_error else []
            if token and endpoint:
                sep = "&" if "?" in endpoint else "?"
                try:
                    lines, close = self._open_rest_stream(self._http, f"{endpoint}{sep}follow=false", token,
                                                          cname, tail, "json")
                    try:
                        out = []
                        for line in lines:
                            out.append(line)
                            if len(out) >= max_lines:
                                break
                        return target, out, ""
                    finally:
                        close()
                except AzureError as exc:
                    problems.append(str(exc))
            if self.log_mode in ("auto", "la"):
                try:
                    return target, self._la_recent(app, "console", rev, rep, cname, tail, max_lines), ""
                except AzureError as exc:
                    problems.append(f"Log Analytics: {exc}")
            if self.log_mode in ("auto", "az"):
                try:
                    return target, self._az_recent(app, "console", rev, rep, cname, tail, max_lines), ""
                except AzureError as exc:
                    problems.append(f"az CLI: {exc}")
            return target, [], " | ".join(problems) or "no log source available"

        lines, errors = {}, {}
        if not targets:
            return lines, errors
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(targets)))) as pool:
            for target, out, error in pool.map(one, targets):
                key = target[:3]
                lines[key] = out
                if error:
                    errors[key] = error
        return lines, errors

    # ---- log stream token (one place, so a 409 is handled the same everywhere) ---------------------------
    LOG_TOKEN_RETRY_SECONDS = 2.0
    LOG_TOKEN_CACHE_SECONDS = 50.0
    LOG_TOKEN_409 = ("Azure could not create a log stream token for this app (409 ErrorGeneratingAuthToken). "
                     "This usually clears when the app has a running replica; trying Log Analytics next.")

    def _log_token(self, app_id: str) -> str:
        """The short-lived token for the app's log stream. Retries once on 409, remembers it for ~50 seconds."""
        cache = self.__dict__.setdefault("_log_tokens", {})
        hit = cache.get(app_id)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        for attempt in (0, 1):
            try:
                token = _p(self._call("POST", f"{ARM}{app_id}/getAuthToken?api-version={API}",
                                          idempotent=True).json(), "token")
            except AzureError as exc:
                if "ErrorGeneratingAuthToken" not in str(exc) and not str(exc).startswith("409"):
                    raise
                if attempt == 0:
                    time.sleep(self.LOG_TOKEN_RETRY_SECONDS)
                    continue
                raise AzureError(self.LOG_TOKEN_409) from exc
            if not token:
                raise AzureError("Azure returned no log stream token for this app.")
            cache[app_id] = (time.monotonic() + self.LOG_TOKEN_CACHE_SECONDS, token)
            return token
        raise AzureError(self.LOG_TOKEN_409)  # not reached

    def log_token_check(self, app_id: str) -> str:
        """"" when a log stream token can be obtained, otherwise a plain explanation (never the token)."""
        try:
            self._log_token(app_id)
        except AzureError as exc:
            return str(exc)
        return ""

    # ---- Log Analytics: the same logs over our own HTTPS session (no az CLI, no log-stream endpoint) ------
    LA_POLL_SECONDS = 5.0

    def _la_auth(self) -> dict:
        with self._lock:
            tok = self.__dict__.get("_la_tok")
            if tok is None or tok.expires_on - 300 < time.time():
                try:
                    tok = self._cred.get_token(la.SCOPE)
                except Exception as exc:
                    raise AzureError(f"No Log Analytics token, run 'az login' ({exc})") from exc
                self._la_tok = tok
            return {"Authorization": "Bearer " + tok.token}

    def _la_workspace(self, app: AppInfo) -> str:
        """The workspace GUID (customerId) the app's environment writes its logs to."""
        cache = self.__dict__.setdefault("_la_workspaces", {})
        by_app = self.__dict__.setdefault("_la_app_workspaces", {})
        if app.id in by_app:   # known already: no ARM read of the app on every poll or reconnect
            return by_app[app.id]
        app_doc = self.app(app.id)
        env_id = _p(app_doc, "managedEnvironmentId") or _p(app_doc, "environmentId") or ""
        if not env_id:
            raise AzureError("Could not find the managed environment of this app.")
        if env_id in cache:
            by_app[app.id] = cache[env_id]
            return cache[env_id]
        env = self._call("GET", f"{ARM}{env_id}?api-version={API}").json()
        destination, customer = la.workspace_from_environment(env)
        if destination == "azure-monitor":
            diag = self._call("GET", f"{ARM}{env_id}/providers/Microsoft.Insights/diagnosticSettings"
                                     f"?api-version={la.DIAGNOSTIC_API}").json()
            workspace_id = la.workspace_resource_id(diag)
            if not workspace_id:
                raise AzureError("This environment sends logs to Azure Monitor, but no diagnostic setting with a "
                                 "Log Analytics workspace was found. " + la.NO_WORKSPACE)
            ws = self._call("GET", f"{ARM}{workspace_id}?api-version={la.WORKSPACE_API}").json()
            customer = _p(ws, "customerId") or ""
        if not customer:
            raise AzureError(la.NO_WORKSPACE)
        cache[env_id] = by_app[app.id] = customer
        return customer

    LA_RETRIES = 3

    def _la_query(self, workspace: str, kql: str) -> list[dict]:
        """One KQL query. Raises MissingTable when this table form does not exist in the workspace.

        Goes through the same concurrency gate and 429 backoff as ARM calls (a query only reads, so a 429 is retried).
        """
        self._ensure_throttle_state()
        for attempt in range(self.LA_RETRIES + 1):
            self._throttle_pause()
            with self._request_gate:
                self._throttle_pause()
                try:
                    resp = self._http.post(la.QUERY_URL.format(workspace=workspace), headers=self._la_auth(),
                                           json={"query": kql, "timespan": "PT2H"}, timeout=(15, 60))
                except requests.exceptions.SSLError as exc:
                    raise AzureError("TLS certificate verification failed; Log Analytics skipped") from exc
                except requests.RequestException as exc:
                    raise AzureError(f"network error at api.loganalytics.io: {exc}") from exc
                self.calls = getattr(self, "calls", 0) + 1
                if resp.status_code != 429:
                    self._request_gate.succeeded()
                    break
                self.throttled = getattr(self, "throttled", 0) + 1
                self.last_throttled = time.monotonic()
                self._request_gate.throttled()
                if attempt >= self.LA_RETRIES:
                    raise ThrottledError(la.error_text(resp.status_code, resp.text))
                delay = self._retry_after(resp, attempt)
                with self._cooldown_lock:
                    self._throttle_until = max(self._throttle_until, time.monotonic() + delay)
            time.sleep(delay)   # outside the gate, so a query that is backing off does not hold a slot
        if resp.status_code in (401, 403):
            raise AzureError(la.NO_ACCESS)
        if la.is_missing_table(resp.status_code, resp.text):
            raise _MissingTable(la.error_text(resp.status_code, resp.text))
        if resp.status_code >= 400:
            raise AzureError(la.error_text(resp.status_code, resp.text))
        try:
            return la.parse_response(resp.json())
        except ValueError as exc:
            raise AzureError("Log Analytics returned an answer that is not JSON") from exc

    def _la_rows(self, workspace: str, kind: str, app: AppInfo, revision: str, replica: str, container: str,
                 tail: int, since: str = "") -> list[dict]:
        forms = self.__dict__.setdefault("_la_forms", {})
        known = forms.get((workspace, kind))
        for form in ([known] if known else la.FORMS):
            kql = la.build_query(kind, form, app.name, revision, replica, container, tail, since)
            try:
                rows = self._la_query(workspace, kql)
            except _MissingTable:
                continue
            forms[(workspace, kind)] = form
            return rows
        raise AzureError(la.NO_TABLE)

    def _la_recent(self, app: AppInfo, kind: str, revision: str, replica: str, container: str, tail: int,
                   max_lines: int) -> list[str]:
        workspace = self._la_workspace(app)
        rows = self._la_rows(workspace, kind, app, revision, replica, container, min(tail, max_lines))
        return [la.to_line(kind, row) for row in rows][-max_lines:]

    def _la_stream(self, kind: str, app: AppInfo, revision: str, replica: str, container: str, tail: int, status):
        """Open a polling 'stream'. The first query runs now, so problems surface here and the caller can fall back."""
        workspace = self._la_workspace(app)
        first = self._la_rows(workspace, kind, app, revision, replica, container, tail)
        closed = threading.Event()
        seen = la.Dedupe()
        if not first:
            status(la.NO_ROWS)

        def lines():
            rows, failures = seen.fresh(first), 0
            while not closed.is_set():
                for row in rows:
                    yield la.to_line(kind, row)
                if closed.wait(self.LA_POLL_SECONDS):
                    return
                try:
                    got = self._la_rows(workspace, kind, app, revision, replica, container,
                                        500 if seen.last else tail, since=seen.last)
                    rows = seen.fresh(got)
                    failures = 0
                except AzureError as exc:
                    failures += 1
                    rows = []
                    if failures >= 3:
                        raise AzureError(f"Log Analytics stopped answering: {exc}") from exc
        return lines(), closed.set

    def _event_urls(self, app: AppInfo):
        try:
            live = _p(self._call("GET", f"{ARM}{app.id}?api-version={API}").json(), "eventStreamEndpoint", "")
        except AzureError:
            live = ""
        url = live or app.event_stream
        if url and "/subscriptions/" in url:
            yield "system events", url

    def _az_recent(self, app: AppInfo, kind: str, revision: str, replica: str, container: str, tail: int,
                   max_lines: int) -> list[str]:
        az = shutil.which("az")
        if not az:
            raise AzureError("az CLI not found on PATH")
        cmd = [az, "containerapp", "logs", "show", "-n", app.name, "-g", app.rg, "--subscription", app.sub,
               "--type", "system" if kind == "system" else "console", "--follow", "false",
               "--tail", str(min(tail, 300)), "--format", "json"]
        if kind != "system":
            cmd += [x for flag, value in (("--revision", revision), ("--replica", replica),
                                          ("--container", container)) if value for x in (flag, value)]
        kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=60, stdin=subprocess.DEVNULL, env=self._az_environment(), **kwargs)
        except (OSError, subprocess.SubprocessError) as exc:
            raise AzureError(f"could not run az: {exc}") from exc
        if result.returncode:
            raise AzureError((result.stderr or result.stdout or f"exit code {result.returncode}").strip()[:300])
        return [line for line in result.stdout.splitlines() if line.strip()][-max_lines:]

    def _log_urls(self, app: AppInfo, revision: str, replica: str, container: str):
        rep_path = f"{app.id}/revisions/{revision}/replicas/{replica}"
        try:
            rep = self._call("GET", f"{ARM}{rep_path}?api-version={API}").json()
            for c in _p(rep, "containers") or []:
                if c.get("name") == container and c.get("logStreamEndpoint"):
                    yield "replica endpoint", c["logStreamEndpoint"], "json"
                    break
        except AzureError:
            pass
        try:
            live = _p(self._call("GET", f"{ARM}{app.id}?api-version={API}").json(), "eventStreamEndpoint", "")
        except AzureError:
            live = ""
        base = live or app.event_stream
        if base and "/subscriptions/" in base:
            base = base[: base.index("/subscriptions/")]
            yield "app event stream", (f"{base}/subscriptions/{app.sub}/resourceGroups/{app.rg}"
                                       f"/containerApps/{app.name}/revisions/{revision}"
                                       f"/replicas/{replica}/logstream"), "json"

    @staticmethod
    def _open_rest_stream(session, url: str, token: str, container: str, tail: int, fmt: str):
        parts = urlsplit(url)
        params = dict(parse_qsl(parts.query))
        params.setdefault("follow", "true")
        params.setdefault("tailLines", str(tail))
        params.setdefault("output", fmt)
        if container:
            params.setdefault("container", container)
        clean = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        where = f"{parts.netloc}{parts.path}"
        # A followed stream of a quiet container can stay silent for a long time: no read timeout there (closing
        # the screen closes the response). A one-off read (follow=false) keeps a bounded read timeout.
        following = str(params.get("follow", "")).lower() != "false"
        try:
            resp = session.get(clean, headers={"Authorization": "Bearer " + token}, params=params,
                               stream=True, timeout=(15, None) if following else (15, 60))
        except requests.exceptions.SSLError as exc:
            raise AzureError(
                "TLS certificate verification failed; REST endpoint skipped"
            ) from exc
        except requests.RequestException as exc:
            raise AzureError(f"network error at {parts.netloc}: {exc}") from exc
        if resp.status_code >= 400:
            text = _error_text(resp)
            resp.close()
            raise AzureError(f"{text} [{where}]")

        def lines():
            try:
                for raw in resp.iter_lines():
                    if raw:
                        yield raw.decode("utf-8", "replace")
            except requests.RequestException as exc:
                raise AzureError(f"log stream disconnected: {exc}") from exc
            finally:
                resp.close()
        return lines(), resp.close

    def _az_environment(self) -> dict[str, str]:
        env = os.environ.copy()
        bundle = getattr(self, "ca_bundle", None) or env.get("ACAPILOT_CA_BUNDLE") or env.get("REQUESTS_CA_BUNDLE")
        if not bundle:
            from .ca_bundle import DEFAULT_PATH  # written by `acapilot fix-certs`
            if DEFAULT_PATH.is_file():
                bundle = str(DEFAULT_PATH)
        if bundle:
            env["REQUESTS_CA_BUNDLE"] = bundle   # the az CLI trusts this PEM; verification stays on
        return env

    # ---- metrics and activity log for one app (fetched only for the selected app) ------------------------
    METRICS_API = "2023-10-01"

    def metrics(self, app_id: str, window: str = "1h") -> dict:
        """Azure Monitor metrics of one app for 1h, 6h or 24h: one call for all six metrics (raw JSON)."""
        from .insights import METRIC_NAMES, WINDOWS
        timespan, interval = WINDOWS.get(window, WINDOWS["1h"])
        return self._call("GET", f"{ARM}{app_id}/providers/Microsoft.Insights/metrics", params={
            "api-version": self.METRICS_API, "metricnames": METRIC_NAMES, "timespan": timespan,
            "interval": interval, "aggregation": "Average,Total,Maximum"}).json()

    def activity(self, app_id: str, days: int = 89, max_pages: int = 3) -> list[dict]:
        """Activity-log events of one app, newest first: who changed, restarted or deployed it (raw JSON)."""
        from .insights import activity_filter
        sub = app_id.split("/")[2]
        url = f"{ARM}/subscriptions/{sub}/providers/Microsoft.Insights/eventtypes/management/values"
        params: dict | None = {"api-version": "2015-04-01", "$filter": activity_filter(app_id, days)}
        events: list[dict] = []
        for _ in range(max_pages):   # newest pages first; three pages are plenty for one app
            data = self._call("GET", url, params=params).json()
            events.extend(data.get("value") or [])
            url, params = data.get("nextLink") or "", None
            if not url:
                break
        return events

    DETECTOR_APIS = ("2024-03-01", "2025-02-02-preview")   # first one that lists detectors wins

    def diagnostic_detectors(self, app_id: str, max_detectors: int = 12) -> list[dict]:
        """Azure's own diagnostics for one app: list the detectors, then read each (raw JSON documents).

        A detector that cannot be read is skipped; throttling ends the reading quietly with what we have.
        """
        from concurrent.futures import ThreadPoolExecutor

        listing, api, last = None, self.DETECTOR_APIS[0], None
        for api in self.DETECTOR_APIS:
            try:
                listing = self._call("GET", f"{ARM}{app_id}/detectors", params={"api-version": api}).json()
                break
            except (AuthExpiredError, CliMissingError):
                raise
            except AzureError as exc:
                last = exc
        if listing is None:
            raise AzureError(f"Azure diagnostics are not available for this app: {last}")
        items = listing if isinstance(listing, list) else listing.get("value") or []
        names = []
        for item in items:
            name = str(item.get("name") or "").rsplit("/", 1)[-1] if isinstance(item, dict) else ""
            if name:
                names.append(name)
        names = names[:max_detectors]
        stop = threading.Event()

        def one(name: str):
            if stop.is_set():
                return None
            try:
                return self._call("GET", f"{ARM}{app_id}/detectors/{name}", params={"api-version": api}).json()
            except ThrottledError:
                stop.set()
            except AzureError:
                pass
            return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            return [doc for doc in pool.map(one, names) if isinstance(doc, dict)]

    def probe_https(self, url: str) -> None:
        """Complete a verified TLS handshake; any HTTP status is sufficient for this diagnostic."""
        response = self._http.get(url, timeout=(5, 10), stream=True)
        response.close()

    def _az_stream(self, app: AppInfo, revision: str, replica: str, container: str, tail: int,
                   kind: str = "console"):
        az = shutil.which("az")
        if not az:
            raise AzureError("az CLI not found on PATH")
        cmd = [az, "containerapp", "logs", "show", "-n", app.name, "-g", app.rg, "--subscription", app.sub,
               "--type", "system" if kind == "system" else "console",
               "--follow", "--tail", str(min(tail, 300)), "--format", "json"]
        if kind != "system":
            cmd += ["--revision", revision, "--replica", replica, "--container", container]
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL,
                                    env=dict(self._az_environment(), PYTHONUNBUFFERED="1"),
                                    **kwargs)
        except OSError as exc:
            raise AzureError(f"could not start az: {exc}") from exc

        def lines():
            try:
                for raw in proc.stdout:
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if line:
                        yield line
                code = proc.wait(timeout=5)
                if code:
                    yield f"ERROR az exited with code {code}"
            finally:
                close()

        def close():
            if proc.poll() is None:
                if os.name == "nt":  # kill az.cmd and the python.exe it started
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
                else:
                    try:
                        os.killpg(proc.pid, 9)
                    except OSError:
                        proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        return lines(), close
