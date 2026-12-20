"""Respect macOS SOCKS settings on each request without changing process-wide proxies."""

import sys
from urllib.parse import urlsplit

import requests


def _mac_proxies(url, proxies):
    # CPython's _scproxy represents a system SOCKS server as {"socks": "http://host:port"}.
    # Requests otherwise only considers the HTTP(S) and "all" entries.
    if not proxies or not proxies.get("socks") or requests.utils.select_proxy(url, proxies):
        return proxies
    if requests.utils.should_bypass_proxies(url, no_proxy=proxies.get("no_proxy")):
        return proxies
    address = proxies["socks"]
    scheme, sep, host = address.partition("://")
    if not sep:
        host, scheme = address, "socks"
    if scheme.lower() in ("http", "socks"):
        address = "socks5h://" + host
    elif scheme.lower() not in ("socks4", "socks4a", "socks5", "socks5h"):
        raise requests.exceptions.InvalidProxyURL("无法识别系统 SOCKS 代理类型。")
    target = urlsplit(url)
    if not target.hostname or target.scheme not in ("http", "https"):
        return proxies
    # Limit the fallback to this destination. Redirects must recheck their own exclusions.
    return {**proxies, target.scheme + "://" + target.hostname: address}


class _MacSession(requests.Session):
    def send(self, request, **kwargs):
        if self.trust_env and "proxies" in kwargs:
            kwargs["proxies"] = _mac_proxies(request.url, kwargs["proxies"])
        return super().send(request, **kwargs)


def http(method, url, **kwargs):
    """One request with the same lifetime as the standard Requests helpers."""
    if sys.platform != "darwin":
        return getattr(requests, method)(url, **kwargs)
    if method == "head":
        kwargs.setdefault("allow_redirects", False)
    with _MacSession() as session:
        return session.request(method, url, **kwargs)
