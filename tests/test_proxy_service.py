"""Tests for ProxyService: URL validation, private-IP blocking, empty and schemeless URL handling."""

import pytest

from apps.core.exceptions import ValidationException
from apps.tools_api.services.proxy_service import ProxyService


class TestProxyService:
    @pytest.mark.asyncio
    async def test_execute_invalid_url(self, settings):
        svc = ProxyService(settings)
        with pytest.raises(ValidationException, match="Invalid URL"):
            await svc.execute("not-a-url")

    @pytest.mark.asyncio
    async def test_execute_private_ip_blocked(self, settings):
        svc = ProxyService(settings)
        with pytest.raises(ValidationException, match="internal"):
            await svc.execute("http://127.0.0.1:8080")

    @pytest.mark.asyncio
    async def test_execute_private_ip_10_blocked(self, settings):
        svc = ProxyService(settings)
        with pytest.raises(ValidationException, match="internal"):
            await svc.execute("http://10.0.0.1:80")

    @pytest.mark.asyncio
    async def test_execute_private_ip_172_blocked(self, settings):
        svc = ProxyService(settings)
        with pytest.raises(ValidationException, match="internal"):
            await svc.execute("http://172.16.0.1:80")

    @pytest.mark.asyncio
    async def test_execute_private_ip_192_168_blocked(self, settings):
        svc = ProxyService(settings)
        with pytest.raises(ValidationException, match="internal"):
            await svc.execute("http://192.168.1.1:80")

    @pytest.mark.asyncio
    async def test_execute_empty_url(self, settings):
        svc = ProxyService(settings)
        with pytest.raises(ValidationException, match="Invalid URL"):
            await svc.execute("")

    @pytest.mark.asyncio
    async def test_execute_hostname_without_scheme(self, settings):
        svc = ProxyService(settings)
        with pytest.raises(ValidationException, match="Invalid URL"):
            await svc.execute("example.com")

    def test_execute_sync_blocks_credentials_scheme_body_port_and_ssrf(self, settings):
        svc = ProxyService(settings)
        with pytest.raises(ValidationException, match="http and https"):
            svc.execute_sync("ftp://example.com/file")
        with pytest.raises(ValidationException, match="embedded credentials"):
            svc.execute_sync("http://user:pass@example.com/")
        with pytest.raises(ValidationException, match="512KB"):
            svc.execute_sync("https://example.com/", method="POST", body="x" * 512_001)
        for bad_ip in ("http://0.0.0.0/", "http://169.254.169.254/latest", "http://[::ffff:127.0.0.1]/"):
            with pytest.raises(ValidationException, match="internal"):
                svc.execute_sync(bad_ip)
        with pytest.raises(ValidationException, match="ports 80/443"):
            svc.execute_sync("http://93.184.216.34:8080/")

    def test_execute_sync_mocked_public_response(self, settings, monkeypatch):
        class _FakeResp:
            status_code = 200
            headers = {"Content-Type": "text/html; charset=utf-8", "Content-Length": "11"}
            encoding = "utf-8"

            def iter_content(self, chunk_size=65536):
                yield b"hello world"

            def close(self):
                pass

        monkeypatch.setattr("requests.request", lambda **kwargs: _FakeResp())
        svc = ProxyService(settings)
        res = svc.execute_sync(
            "https://93.184.216.34/page",
            headers={"Authorization": "secret", "X-Custom": "ok"},
        )
        assert res["status_code"] == 200
        assert res["body"] == "hello world"
