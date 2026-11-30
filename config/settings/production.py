from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403, F405

DEBUG = False

if ENV in ("prod", "production"):  # noqa: F405
    if (
        not SECRET_KEY  # noqa: F405
        or SECRET_KEY.startswith("django-insecure-")  # noqa: F405
        or SECRET_KEY == "change-me"  # noqa: F405
        or len(SECRET_KEY) < 32  # noqa: F405
    ):
        raise ImproperlyConfigured(
            "Production (ENV=prod) requires a strong SECRET_KEY (>=32 chars, not default/change-me)."
        )
    if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:  # noqa: F405
        raise ImproperlyConfigured(
            "Production (ENV=prod) requires explicit ALLOWED_HOSTS without wildcards."
        )

# --- Reverse proxy / TLS ---------------------------------------------------
# TLS terminates at Cloudflare + Nginx, which forward X-Forwarded-Proto/Host.
# Redirecting to HTTPS here would loop (the origin already sees http), so keep
# SECURE_SSL_REDIRECT=False and trust the proxy header instead.
SECURE_SSL_REDIRECT = False
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True

# --- CSRF ------------------------------------------------------------------
# Global CSRF protection is enabled in MIDDLEWARE. Stateless public JSON APIs
# (apps/tools_api, contact) opt out explicitly with @csrf_exempt; no sessions or
# auth cookies are used, so these origins are the only trusted ones.
CSRF_TRUSTED_ORIGINS = [
    "https://www.storybrainai.com",
    "https://storybrainai.com",
]
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_SAMESITE = "Lax"

# --- Cookies / headers -----------------------------------------------------
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"

# HSTS (with preload) is emitted by apps.core.middleware.SecurityHeadersMiddleware,
# so Django's own HSTS setting stays off to avoid a duplicate/conflicting header.
SECURE_HSTS_SECONDS = 0

SILENCED_SYSTEM_CHECKS = [
    "security.W001",  # SECURE_HSTS_SECONDS: set by SecurityHeadersMiddleware
    "security.W002",  # HSTS includeSubDomains: set by SecurityHeadersMiddleware
    "security.W003",  # HSTS preload: set by SecurityHeadersMiddleware
    "security.W004",  # SECURE_SSL_REDIRECT: intentionally False (edge TLS)
    "security.W008",  # SECURE_SSL_REDIRECT: intentionally False (edge TLS)
]

