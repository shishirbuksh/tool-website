"""Integration tests for all HTTP endpoints: pages, SEO, catalog, analytics, health, crypto, and security headers."""

import struct
import zlib

from tests.conftest import DjangoTestClientWrapper

client = DjangoTestClientWrapper()


def _make_png(r=255, g=0, b=0):
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    ihdr_crc = zlib.crc32(b"IHDR" + ihdr_data)
    ihdr = struct.pack(">I", 13) + b"IHDR" + ihdr_data + struct.pack(">I", ihdr_crc)
    raw = b"\x00" + bytes([r, g, b])
    compressed = zlib.compress(raw)
    idat_crc = zlib.crc32(b"IDAT" + compressed)
    idat = struct.pack(">I", len(compressed)) + b"IDAT" + compressed + struct.pack(">I", idat_crc)
    iend_crc = zlib.crc32(b"IEND")
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", iend_crc)
    return sig + ihdr + idat + iend


class TestPages:
    def test_homepage(self):
        resp = client.get("/")
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]

    def test_tools_directory(self):
        resp = client.get("/tools")
        assert resp.status_code == 200

    def test_directory_redirect(self):
        resp = client.get("/directory", follow_redirects=False)
        assert resp.status_code in (301, 302, 307, 308)
        assert "/tools" in resp.headers.get("location", "")

    def test_offline_noindex(self):
        resp = client.get("/offline")
        assert resp.status_code == 200
        assert 'name="robots"' in resp.text and "noindex" in resp.text

    def test_500_template_exists(self):
        import os

        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        assert os.path.isfile(os.path.join(base, "templates", "pages", "500.html"))

    def test_pdf_tools_two_hop_documented(self):
        r1 = client.get("/PDF-TOOLS", follow_redirects=False)
        assert r1.status_code in (301, 302, 307, 308)
        assert "/pdf-tools" in r1.headers.get("location", "")
        r2 = client.get("/pdf-tools", follow_redirects=False)
        assert r2.status_code in (301, 302, 307, 308)
        assert "/productivity-tools" in r2.headers.get("location", "")

    def test_trailing_slash_307_pinned(self):
        resp = client.get("/tools/", follow_redirects=False)
        assert resp.status_code in (301, 302, 307, 308)
        assert (
            resp.headers.get("location", "").rstrip("/").endswith("/tools")
            or resp.headers.get("location", "") == "/tools"
        )

    def test_homepage_contains_all_tools(self):
        resp = client.get("/")
        assert resp.status_code == 200
        assert 'id="tools"' in resp.text
        assert 'id="toolSearchInput"' in resp.text
        assert 'id="toolsGrid"' in resp.text

    def test_qr_generator_returns_200(self):
        resp = client.get("/tool/qr-generator")
        assert resp.status_code == 200

    def test_css_filter_generator_returns_200(self):
        resp = client.get("/tool/css-filter-generator")
        assert resp.status_code == 200
        assert "cfgFilters" in resp.text
        assert "cfgPresets" in resp.text
        assert "cfgCssOutput" in resp.text
        assert "cfgPreviewBox" in resp.text
        assert "backdrop-filter" in resp.text
        assert "cfgDsEnable" in resp.text
        assert "cfgSaveLib" in resp.text
        assert "cfgCopyLink" in resp.text
        assert "cfgPlayBtn" in resp.text

    def test_css_animation_generator_returns_200(self):
        resp = client.get("/tool/css-animation-generator")
        assert resp.status_code == 200
        assert "cagTimelineTrack" in resp.text
        assert "cagPreviewBox" in resp.text
        assert "cagAnimStyle" in resp.text
        assert "cagCssOutput" in resp.text
        assert "cagPlayBtn" in resp.text
        assert "cagPropsContainer" in resp.text
        assert "cagPresets" in resp.text
        assert "cagBgBtns" in resp.text
        assert "cagCopyCss" in resp.text
        assert "cagTimingContainer" in resp.text

    def test_negative_marking_calculator_returns_200(self):
        resp = client.get("/tool/negative-marking-calculator")
        assert resp.status_code == 200
        assert "nmcExamSelect" in resp.text
        assert "nmcModeTabs" in resp.text
        assert "nmcNetScore" in resp.text
        assert "nmcPdfBtn" in resp.text
        assert "nmcFormulaTrace" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_exam_photo_signature_resizer_returns_200(self):
        resp = client.get("/tool/exam-photo-signature-resizer")
        assert resp.status_code == 200
        assert "eprExamSelect" in resp.text
        assert "eprDownloadBtn" in resp.text
        assert "eprCleanPaper" in resp.text
        assert "eprStampToggle" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_exam_age_eligibility_calculator_returns_200(self):
        resp = client.get("/tool/exam-age-eligibility-calculator")
        assert resp.status_code == 200
        assert "eaeExamSelect" in resp.text
        assert "eaeVerdictBadge" in resp.text
        assert "eaeMatrixBody" in resp.text
        assert "eaePdfBtn" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_attendance_calculator_returns_200(self):
        resp = client.get("/tool/attendance-calculator")
        assert resp.status_code == 200
        assert "atcAttended" in resp.text
        assert "atcHeld" in resp.text
        assert "atcSafeBunks" in resp.text
        assert "atcFormulaTrace" in resp.text
        assert "atcPdfBtn" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_cgpa_percentage_calculator_returns_200(self):
        resp = client.get("/tool/cgpa-percentage-calculator")
        assert resp.status_code == 200
        assert "cpcUniSelect" in resp.text
        assert "cpcModeTabs" in resp.text
        assert "cpcHeroValue" in resp.text
        assert "cpcMatrixBody" in resp.text
        assert "cpcPdfBtn" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_marks_percentage_calculator_returns_200(self):
        resp = client.get("/tool/marks-percentage-calculator")
        assert resp.status_code == 200
        assert "mpcPresets" in resp.text
        assert "mpcModeTabs" in resp.text
        assert "mpcHeroPct" in resp.text
        assert "mpcTableBody" in resp.text
        assert "mpcPdfBtn" in resp.text
        assert "mpcRuleSelect" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_student_tools_hub_returns_200(self):
        resp = client.get("/student-tools")
        assert resp.status_code == 200
        assert "shGoalTabs" in resp.text
        assert "shTrackTabs" in resp.text
        assert "shSearchInput" in resp.text
        assert "/tool/negative-marking-calculator" in resp.text
        assert "/tool/marks-percentage-calculator" in resp.text
        assert "/tool/exam-photo-signature-resizer" in resp.text
        assert "/static/og-student-tools.webp" in resp.text
        assert '"@type":"CollectionPage"' in resp.text
        assert '"@type":"ItemList"' in resp.text
        assert '"@type":"FAQPage"' in resp.text
        assert "icon-missing" not in resp.text

    def test_exam_typing_speed_test_returns_200(self):
        resp = client.get("/tool/exam-typing-speed-test")
        assert resp.status_code == 200
        assert "ettPresets" in resp.text
        assert "ettModeTabs" in resp.text
        assert "ettHeroWpm" in resp.text
        assert "ettPassageBox" in resp.text
        assert "ettTypingInput" in resp.text
        assert "ettPdfBtn" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_passing_marks_calculator_returns_200(self):
        resp = client.get("/tool/passing-marks-calculator")
        assert resp.status_code == 200
        assert "pmcPresets" in resp.text
        assert "pmcModeTabs" in resp.text
        assert "pmcHeroMarks" in resp.text
        assert "pmcMatrixBody" in resp.text
        assert "pmcPdfBtn" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_gpa_scale_converter_returns_200(self):
        resp = client.get("/tool/gpa-scale-converter")
        assert resp.status_code == 200
        assert "gscPresets" in resp.text
        assert "gscModeTabs" in resp.text
        assert "gscHeroPrimary" in resp.text
        assert "gscRefTableBody" in resp.text
        assert "gscPdfBtn" in resp.text
        assert '"@type":"SoftwareApplication"' in resp.text or '"@type": "SoftwareApplication"' in resp.text
        assert '"@type":"FAQPage"' in resp.text or '"@type": "FAQPage"' in resp.text

    def test_invalid_tool_returns_404(self):
        resp = client.get("/tool/this-tool-does-not-exist")
        assert resp.status_code == 404

    def test_sitemap_page(self):
        resp = client.get("/sitemap")
        assert resp.status_code == 200

    def test_offline_page(self):
        resp = client.get("/offline")
        assert resp.status_code == 200

    def test_service_worker(self):
        resp = client.get("/sw.js")
        assert resp.status_code == 200


class TestSEORoutes:
    def test_sitemap_xml(self):
        resp = client.get("/sitemap.xml")
        assert resp.status_code == 200
        assert "application/xml" in resp.headers["content-type"]
        assert "storybrainai.com" in resp.text

    def test_legacy_sitemap_redirects(self):
        for path in [
            "/page-sitemap.xml",
            "/post-sitemap.xml",
            "/pages-sitemap.xml",
            "/posts-sitemap.xml",
            "/category-sitemap.xml",
            "/tools-sitemap.xml",
            "/sitemap_index.xml",
            "/sitemap-index.xml",
        ]:
            resp = client.get(path, follow_redirects=False)
            assert resp.status_code == 301, f"Failed on {path}"
            assert resp.headers["location"] == "/sitemap.xml", f"Failed destination on {path}"

    def test_robots_txt(self):
        resp = client.get("/robots.txt")
        assert resp.status_code == 200
        assert "Sitemap" in resp.text

    def test_robot_txt_alias(self):
        resp = client.get("/robot.txt", follow_redirects=False)
        assert resp.status_code == 301
        assert resp.headers["location"] == "/robots.txt"

    def test_llms_txt(self):
        resp = client.get("/llms.txt")
        assert resp.status_code == 200
        assert "StoryBrain" in resp.text


class TestCatalogAPI:
    def test_tools_catalog(self):
        resp = client.get("/api/tools/catalog")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 10
        for tool in data:
            assert "name" in tool
            assert "url" in tool
            assert "desc" in tool
            assert "category" in tool

    def test_catalog_tool_has_url(self):
        resp = client.get("/api/tools/catalog")
        data = resp.json()
        for tool in data:
            assert tool["url"].startswith("/tool/")
            assert len(tool["name"]) > 0

    def test_tools_search_partial_endpoint_is_separate_from_catalog(self):
        # The HTML fragment must never share a URL with the JSON catalog.
        html = client.get("/api/tools/search", headers={"HX-Request": "true"})
        assert html.status_code == 200
        assert "text/html" in html.headers.get("content-type", "")
        js = client.get("/api/tools/search")
        assert js.status_code == 200
        assert "application/json" in js.headers.get("content-type", "")
        assert isinstance(js.json(), list)


class TestAnalyticsAPI:
    def test_track(self):
        resp = client.post("/api/track", json={"name": "test_tool", "category": "test"})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True

    def test_analytics_top(self):
        # Must come from localhost (internal guard)
        resp = client.get("/api/analytics/top", headers={"X-Real-IP": "127.0.0.1"})
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, dict)

    def test_analytics_top_forbidden_from_external(self):
        resp = client.get("/api/analytics/top", headers={"X-Real-IP": "8.8.8.8"})
        assert resp.status_code == 403


class TestHealthEndpoints:
    def test_healthz(self):
        resp = client.get("/healthz")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    def test_readyz(self):
        resp = client.get("/readyz")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    def test_metrics(self):
        # Must come from localhost (internal guard)
        resp = client.get("/metrics", headers={"X-Real-IP": "127.0.0.1"})
        assert resp.status_code == 200
        assert "http_requests_total" in resp.text

    def test_metrics_forbidden_from_external(self):
        resp = client.get("/metrics", headers={"X-Real-IP": "8.8.8.8"})
        assert resp.status_code == 403


class TestCryptoAsync:
    def test_predict_crypto_async_returns_job_id(self):
        resp = client.get("/api/predict-crypto-async?symbol=BTC-USD")
        assert resp.status_code == 200
        data = resp.json()
        assert "job_id" in data
        assert data["status"] in ("pending", "running", "done")
        status_resp = client.get(f"/api/jobs/{data['job_id']}")
        assert status_resp.status_code == 200

    def test_analyze_crypto_trend_async_returns_job_id(self):
        resp = client.get("/api/analyze-crypto-trend-async?symbol=BTC-USD")
        assert resp.status_code == 200
        data = resp.json()
        assert "job_id" in data
        assert data["status"] in ("pending", "running")

    def test_get_job_status_not_found(self):
        resp = client.get("/api/jobs/nonexistent-id")
        assert resp.status_code == 404


class TestSecurityHeaders:
    def test_hsts_header(self):
        resp = client.get("/")
        assert "strict-transport-security" in {k.lower(): v for k, v in resp.headers.items()}

    def test_xframe_options(self):
        resp = client.get("/")
        assert resp.headers.get("x-frame-options") == "DENY" or resp.headers.get("X-Frame-Options") == "DENY"

    def test_xcontent_type_options(self):
        resp = client.get("/")
        val = resp.headers.get("x-content-type-options") or resp.headers.get("X-Content-Type-Options")
        assert val == "nosniff"


class TestNewRouteFeatures:
    def test_contact_submission(self):
        import os
        import sqlite3

        from django.conf import settings

        resp = client.post(
            "/api/contact",
            json={"name": "Alice", "email": "alice@example.com", "message": "Hello world"},
        )
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

        db_path = os.path.join(settings.BASE_DIR, "var", "data", "analytics.db")
        assert os.path.isfile(db_path)
        conn = sqlite3.connect(db_path)
        row = conn.execute(
            "SELECT name, email, message FROM contact_messages WHERE email = ? ORDER BY id DESC LIMIT 1",
            ("alice@example.com",),
        ).fetchone()
        conn.close()
        assert row == ("Alice", "alice@example.com", "Hello world")

    def test_tool_schema_excludes_unbacked_aggregate_rating(self):
        resp = client.get("/tool/bmi-calculator")
        assert resp.status_code == 200
        assert '"aggregateRating"' not in resp.text

    def test_external_cdn_scripts_require_sri(self):
        import glob
        import re

        for f in glob.glob("templates/tools/*.html"):
            txt = open(f, encoding="utf-8").read()
            for tag in re.findall(r'<script\b[^>]*src=["\']https?://[^"\']+["\'][^>]*>', txt):
                assert 'integrity="sha384-' in tag, f"Missing SRI in {f}: {tag}"

    def test_contact_submission_invalid(self):
        resp = client.post("/api/contact", json={"name": "", "email": "invalid", "message": ""})
        assert resp.status_code in (400, 422)

    def test_fng_invalid_limit(self):
        resp = client.get("/api/fng?limit=0")
        assert resp.status_code == 400
        resp2 = client.get("/api/fng?limit=999")
        assert resp2.status_code == 400

    def test_convert_to_pdf_invalid_type(self):
        resp = client.post(
            "/api/convert-to-pdf",
            files={"file": ("test.exe", b"binary content", "application/x-msdownload")},
        )
        assert resp.status_code == 400

    def test_convert_to_pdf_corrupt_image(self):
        resp = client.post(
            "/api/convert-to-pdf",
            files={"file": ("test.png", b"not-a-valid-image", "image/png")},
        )
        assert resp.status_code in (400, 422)

    def test_remove_background_unsupported_type(self):
        resp = client.post(
            "/api/remove-background",
            files={"image": ("test.txt", b"plain text", "text/plain")},
        )
        assert resp.status_code == 400

    def test_remove_watermark_invalid_algo(self):
        resp = client.post(
            "/api/remove-watermark",
            files={
                "image": ("img.png", _make_png(), "image/png"),
                "mask": ("mask.png", _make_png(), "image/png"),
            },
            data={"algorithm": "invalid_algo"},
        )
        assert resp.status_code == 400

    def test_nft_requires_key_for_external(self):
        resp = client.post(
            "/api/generate-nft",
            json={"prompt": "cyberpunk city", "provider": "openai"},
        )
        assert resp.status_code == 401

    def test_nft_local_returns_valid_svg_data_uri(self):
        resp = client.post(
            "/api/generate-nft",
            json={"prompt": "cyberpunk city", "provider": "local"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["image_url"].startswith("data:image/svg+xml;base64,")

    def test_proxy_blocks_private_ip(self):
        resp = client.post(
            "/api/proxy-request",
            json={"url": "http://127.0.0.1:8000/secret", "method": "GET"},
        )
        # SSRF policy denials are 403; legacy 400/422 kept for compatibility.
        assert resp.status_code in (400, 403, 422)

    def test_proxy_missing_url(self):
        resp = client.post(
            "/api/proxy-request",
            json={},
        )
        assert resp.status_code == 400
        assert "URL parameter required" in resp.json()["detail"]

    def test_proxy_forwards_url_and_method(self, monkeypatch):
        called_args = {}

        async def fake_execute(self, url, method="GET", headers=None, body=None):
            called_args["url"] = url
            called_args["method"] = method
            return {"status": "success", "status_code": 200, "body": "<html><title>Test</title></html>"}

        from apps.tools_api.services.proxy_service import ProxyService

        monkeypatch.setattr(ProxyService, "execute", fake_execute)

        resp = client.post(
            "/api/proxy-request",
            json={"url": "https://example.com/test", "method": "GET"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "success"
        assert called_args["url"] == "https://example.com/test"
        assert called_args["method"] == "GET"

    def test_empty_job_id(self):
        resp = client.get("/api/jobs/%20")
        assert resp.status_code in (400, 404)

    def test_youtube_channel_missing_param(self):
        resp = client.get("/api/youtube-channel")
        assert resp.status_code == 400
        assert resp.json()["success"] is False

    def test_youtube_channel_invalid_handle(self):
        resp = client.get("/api/youtube-channel?q=%20%20%20")
        assert resp.status_code == 400
        assert resp.json()["success"] is False

    def test_youtube_channel_cached_or_live(self):
        from django.core.cache import cache

        cache.set(
            "yt_ch_testmockchannel",
            {
                "success": True,
                "title": "Test Mock Channel",
                "handle": "@testmockchannel",
                "subs_text": "500K",
                "subs_num": 500000,
                "vids_text": "150",
                "vids_num": 150,
                "avatar": "https://yt3.googleusercontent.com/test",
                "niche": "tech",
                "cpm": 12.0,
                "shorts_pct": 25,
                "estimated_views": 625000,
            },
            300,
        )
        resp = client.get("/api/youtube-channel?q=@testmockchannel")
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["title"] == "Test Mock Channel"
        assert data["subs_num"] == 500000
        assert data["niche"] == "tech"


class TestHeadersAndCaching:
    def test_favicon_cache_control(self):
        resp = client.get("/favicon.ico")
        if resp.status_code == 200:
            assert "cache-control" in {k.lower(): v for k, v in resp.headers.items()}
            assert "max-age" in resp.headers.get("cache-control", "").lower()

    def test_ads_txt_cache_control(self):
        resp = client.get("/ads.txt")
        if resp.status_code == 200:
            assert "cache-control" in {k.lower(): v for k, v in resp.headers.items()}
            assert "max-age" in resp.headers.get("cache-control", "").lower()

    def test_static_sw_cache_control(self):
        resp = client.get("/static/sw.js")
        if resp.status_code == 200:
            cc = resp.headers.get("cache-control", "")
            assert "no-store" in cc or "no-cache" in cc

    def test_cors_expose_headers(self):
        client.options(
            "/api/tools/catalog",
            headers={
                "Origin": "http://localhost:8090",
                "Access-Control-Request-Method": "GET",
            },
        )
        # Either preflight or simple request with Origin should expose X-Request-ID
        simple_resp = client.get(
            "/api/tools/catalog",
            headers={"Origin": "http://localhost:8090"},
        )
        assert "x-request-id" in simple_resp.headers.get("access-control-expose-headers", "").lower()
