"""Coordinate a single reconnect across all HTTP lanes in one production job."""

from __future__ import annotations

import time
from threading import Lock
from urllib.parse import urlsplit

import requests

from ..network import http

from .. import runs
from .diagnostics import failure


class NetworkPause(Exception):
    """Keep incomplete operations out of optional-stage fallback handlers."""


def reachable(url):
    """No model call, request body, credentials, URL parameters or redirects."""
    target = urlsplit(url)
    if not target.hostname or target.username is not None:
        return False
    try:
        with http("head",
            f"{target.scheme}://{target.netloc}/",
            auth=lambda request: request,
            allow_redirects=False,
            timeout=(2, 3),
        ) as response:
            # A root path returning 401, 404 or 405 is still a working connection.
            return 200 <= response.status_code < 500
    except requests.RequestException:
        return False


class Connection:
    LOST = frozenset(
        {
            "ConnectionError",
            "ConnectTimeout",
            "ProxyError",
            "ReadTimeout",
            "Timeout",
            "ChunkedEncodingError",
            "ConnectionResetError",
        }
    )
    UNCERTAIN = frozenset({"ReadTimeout", "Timeout", "ChunkedEncodingError"})

    def __init__(self, check_stopped, notify, *, interactive=True):
        self.check_stopped = check_stopped
        self.notify = notify
        self.interactive = interactive
        self.lock = Lock()
        self.generation = 0
        self.paused = ""

    def check(self):
        self.check_stopped()
        if self.paused:
            raise NetworkPause(self.paused)

    def delay(self, seconds):
        until = time.monotonic() + seconds
        while (remaining := until - time.monotonic()) > 0:
            self.check()
            time.sleep(min(0.2, remaining))

    def send(self, url, request):
        failures = 0
        while True:
            # Do not serialize healthy calls. Only the probe owns the lock
            # while the network is down, so queued requests wait for it.
            with self.lock:
                self.check()
                stamp = self.generation
            reply = request()
            code = reply[1].partition(" ")[0]
            if code not in self.LOST:
                return reply
            stage, role, _, _ = runs.current_operation()
            if (
                role == "clock" or stage in ("audit-localize", "judge-localize")
            ) and code in self.UNCERTAIN:
                # Supplemental requests have a local or original-draft fallback.
                # Do not pause unrelated audio requests or replay this one.
                self.check()
                return reply
            failures += 1
            with self.lock:
                self.check()
                if failures >= 3:
                    self.paused = failure(
                        "连接反复中断，已暂停", status=code, seconds=reply[2]
                    )
                    raise NetworkPause(self.paused)
                if stamp != self.generation:
                    continue
                if code in self.UNCERTAIN and reachable(url):
                    # Server may already have billed this request. Do not
                    # automatically replay a slow response on a healthy link.
                    # Preserve the originating call's label for all waiting
                    # workers, even if another worker reports the error first.
                    cause = (
                        "响应中断" if code == "ChunkedEncodingError" else "等待响应超时"
                    )
                    self.paused = (
                        failure(cause, status=code, seconds=reply[2])
                        + " 扣费状态未知，未自动重发。"
                    )
                    raise NetworkPause(self.paused)
                self.notify(True)
                wait = 1
                since = time.monotonic()
                while True:
                    self.delay(wait)
                    if reachable(url):
                        break
                    if not self.interactive and time.monotonic() - since > 60:
                        self.paused = failure(
                            "网络仍未恢复，请联网后用相同参数继续", status=code
                        )
                        raise NetworkPause(self.paused)
                    wait = min(10, wait * 2)
                self.check()
                self.generation += 1
                self.notify(False)
