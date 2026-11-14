import ipaddress

import pytest

from tech_article_translator.resources.net_guard import NetGuard, NetGuardError

GUARD = NetGuard()


class TestValidateUrl:
    @pytest.mark.parametrize("url", [
        "http://example.com/a",
        "https://example.com/a?b=1",
    ])
    def test_public_http_ok(self, url):
        assert GUARD.validate_url(url) == url

    @pytest.mark.parametrize("url", [
        "ftp://example.com/x",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "not a url",
        "http://",
    ])
    def test_bad_scheme_rejected(self, url):
        with pytest.raises(NetGuardError):
            GUARD.validate_url(url)

    @pytest.mark.parametrize("host", [
        "localhost",
        "127.0.0.1",
        "0.0.0.0",
        "10.1.2.3",
        "192.168.1.1",
        "172.16.0.5",
        "169.254.169.254",
        "::1",
        "[::1]",
        "2130706433",  # 127.0.0.1 in decimal
        "0x7f.0.0.1",
    ])
    def test_private_hosts_rejected(self, host):
        with pytest.raises(NetGuardError):
            GUARD.validate_url(f"http://{host}/x")


class TestPrivateIp:
    @pytest.mark.parametrize("ip", [
        "127.0.0.1", "10.0.0.1", "172.16.1.1", "172.31.255.255",
        "192.168.0.1", "169.254.1.1", "0.0.0.0", "::1", "fe80::1", "fc00::1",
    ])
    def test_private(self, ip):
        assert NetGuard.is_private_ip(ip) is True

    @pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1", "2606:4700::1"])
    def test_public(self, ip):
        assert NetGuard.is_private_ip(ip) is False

    def test_hostname_resolution_checked(self, monkeypatch):
        import socket

        monkeypatch.setattr(
            socket, "getaddrinfo",
            lambda *a, **k: [(None, None, None, "", ("10.0.0.9", 443))],
        )
        with pytest.raises(NetGuardError):
            GUARD.validate_url("https://evil.example.com/x")
