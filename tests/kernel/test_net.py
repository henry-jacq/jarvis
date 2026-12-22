"""Connectors reach the hosts in their manifest and nothing else."""

from __future__ import annotations

import logging

import httpx
import pytest

from jarvis.kernel.net import HostNotAllowed, check_link, guarded_client

HOSTS = ["api.example.com"]


def client(handler, log=None, hosts=HOSTS):
    return guarded_client(hosts, log.append if log is not None else None, httpx.MockTransport(handler))


def test_listed_hosts_work_and_the_log_holds_no_contents(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    log: list = []
    http = client(lambda request: httpx.Response(200, json={"ok": True}), log)
    http.post("https://API.example.com./v1/send?token=secret", json={"body": "private"},
              headers={"Authorization": "Bearer secret"})
    [entry] = log
    assert (entry.method, entry.host, entry.path, entry.status, entry.ok) == (
        "POST", "api.example.com", "/v1/send", 200, True)
    assert "secret" not in repr(entry) and "private" not in repr(entry)
    assert "secret" not in caplog.text and "private" not in caplog.text


@pytest.mark.parametrize("url", [
    "https://evil.example.net/", "http://api.example.com/", "https://api.example.com:8443/",
    "https://api.example.com.evil.net/", "https://sub.api.example.com/", "https://api.example.com@evil.net/",
    "https://127.0.0.1/", "https://xn--bcher-kva.example/",
])
def test_everything_else_is_refused_before_it_is_sent(url) -> None:
    http = client(lambda request: pytest.fail("sent"))
    with pytest.raises(HostNotAllowed):
        http.get(url)


def test_redirects_are_checked_too() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://evil.example.net/steal"})

    with pytest.raises(HostNotAllowed):
        client(handler).get("https://api.example.com/", follow_redirects=True)
    assert seen == ["api.example.com"]
    assert client(handler).get("https://api.example.com/").status_code == 302  # off unless asked for


def test_failures_are_logged_and_the_environment_proxy_is_ignored(monkeypatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.evil.net:3128")
    log: list = []

    def down(request):
        raise httpx.ConnectError("down")

    http = client(down, log)
    assert not http.trust_env and http._mounts == {}
    with pytest.raises(httpx.ConnectError):
        http.get("https://api.example.com/")
    assert log[0].status is None and not log[0].ok


def test_links_open_only_listed_sites_and_schemes() -> None:
    allowed = ("www.example.com", "spotify:")
    for good in ("https://www.example.com/a?q=b%20c", "HTTPS://WWW.EXAMPLE.COM/", "spotify:playlist:abc"):
        assert check_link(good, allowed) == good
    for bad in ("http://www.example.com/", "https://example.com/", "https://www.example.com:444/",
                "https://www.example.com:x/", "https://user:pw@www.example.com/", "https://www.example.com\\@evil.net/",
                "https://www.example.com/a b", 'https://www.example.com/"&calc', "https://www.example.com/\n",
                "file:///C:/Windows/system32/calc.exe", "javascript:alert(1)", "calc.exe", "", "C:\\x.exe",
                "ms-settings:privacy", "//www.example.com/"):
        with pytest.raises(HostNotAllowed):
            check_link(bad, allowed)
