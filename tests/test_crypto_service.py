"""Tests for CryptoService: graceful missing-dependency handling."""

import importlib.util

import pytest

from apps.core.exceptions import ServiceError
from apps.tools_api.services.crypto_service import CryptoService


def _has_spec(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# These tests assert the *missing-dependency* error path. When the real
# dependencies are installed the service takes the live-data path instead
# (network access), so the ServiceError expectation no longer applies — skip.
_REQUIRES_MISSING_DEPS = _has_spec("yfinance") and _has_spec("pandas")
skip_if_deps_installed = pytest.mark.skipif(
    _REQUIRES_MISSING_DEPS,
    reason="yfinance+pandas installed: service uses live-data path, not the missing-deps error",
)


class TestCryptoService:
    @skip_if_deps_installed
    @pytest.mark.asyncio
    async def test_predict_missing_deps(self, settings):
        svc = CryptoService(settings)
        with pytest.raises(ServiceError) as exc:
            await svc.predict("BTC-USD")
        msg = str(exc.value.detail)
        assert any(dep in msg for dep in ["yfinance", "rust_predictor", "Prophet", "pandas"])

    @skip_if_deps_installed
    @pytest.mark.asyncio
    async def test_analyze_trend_missing_deps(self, settings):
        svc = CryptoService(settings)
        with pytest.raises(ServiceError) as exc:
            await svc.analyze_trend("BTC-USD")
        msg = str(exc.value.detail)
        assert any(dep in msg for dep in ["yfinance", "rust_predictor", "Prophet", "pandas"])

    def test_invalid_symbol_rejected(self, settings):
        svc = CryptoService(settings)
        with pytest.raises(ServiceError, match="Invalid symbol format"):
            svc._run_analysis_sync("bad!symbol", period="1y", lookback=20, rust_epochs=10)

    def test_spot_helpers_and_fallbacks(self, monkeypatch):
        from apps.tools_api.services import crypto_service as cs

        assert cs._positive_float("12.5") == 12.5
        assert cs._positive_float(-1) is None
        assert cs._positive_float("nan") is None
        assert cs._age_seconds(cs._iso_utc()) >= 0
        assert cs._age_seconds("invalid") == 0

        def fake_get(url, *, params=None, timeout=6.0):
            if "frankfurter" in url:
                return {"date": "2026-12-01", "rates": {"EUR": 0.9, "GBP": 0.8}}
            if "coingecko" in url:
                return {"bitcoin": {"usd": 90000, "eur": 81000, "last_updated_at": 1700000000}}
            return []

        monkeypatch.setattr(cs, "_http_get_json", fake_get)
        res = cs._fetch_spot_rates_sync()
        assert res["status"] == "live"
        assert res["rates"]["BTC"]["USD"] == 90000.0

        def fake_binance(url, *, params=None, timeout=6.0):
            if "frankfurter" in url:
                return {"date": "2026-12-01", "rates": {"EUR": 0.9}}
            if "coingecko" in url:
                raise RuntimeError("rate limited")
            return [{"symbol": "BTCUSDT", "price": "91000.0"}]

        monkeypatch.setattr(cs, "_http_get_json", fake_binance)
        res2 = cs._fetch_spot_rates_sync()
        assert res2["status"] == "live"
        assert res2["source"] == "binance"
        assert res2["rates"]["BTC"]["USD"] == 91000.0

        monkeypatch.setattr(cs, "_http_get_json", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("down")))
        res3 = cs._fetch_spot_rates_sync()
        assert res3["status"] == "unavailable"
