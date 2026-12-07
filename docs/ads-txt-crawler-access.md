# `/ads.txt` access for Google crawlers

`https://www.storybrainai.com/ads.txt` must return **HTTP 200** with
`Content-Type: text/plain; charset=utf-8` for every visitor and crawler —
including `Googlebot`, `Mediapartners-Google`, `AdsBot-Google`, and
`Google-AdSense`.

The Django view (`config.urls.ads_txt`) and the new Nginx exact-match location
(`deploy/nginx/ads-txt.conf`) contain no User-Agent checks. If a headless
crawler still gets **403 / PERMISSION_DENIED** while `curl` gets **200**, the
block is happening at Cloudflare, not at the origin.

## 1. Confirm the origin is clean

On the VPS:

```bash
curl -sS -D - -o /dev/null -A "Mediapartners-Google" http://127.0.0.1:8090/ads.txt
curl -sS -D - -o /dev/null -A "Mediapartners-Google" http://127.0.0.1/ads.txt
```

Both must be `200`, `content-type: text/plain; charset=utf-8`. If the
Gunicorn one is 200 but the Nginx one is 403, inspect the vhost:

```bash
sudo nginx -T | grep -n -i -E "ads\.txt|user_agent|bot|deny|limit_req|map"
```

Look for a `map $http_user_agent` / `if ($http_user_agent ...)` block or a
CloudPanel bot-protection snippet. Remove `/ads.txt` from it, or install the
exact-match location from `deploy/nginx/ads-txt.conf` (which wins over
prefix/regex locations for that URI).

## 2. Add a Cloudflare WAF skip rule (most common cause)

Cloudflare Bot Fight Mode / Browser Integrity Check / Managed Challenge can
challenge non-browser clients and return 403. `/ads.txt` is a public,
static file, so skipping these checks for it is safe.

Cloudflare dashboard → the `storybrainai.com` zone →

1. **Security → WAF → Custom rules → Create rule**
   - Name: `Allow ads.txt`
   - Expression: `(http.request.uri.path eq "/ads.txt")`
   - Action: **Skip**
   - Skip: **Bot Fight Mode**, **Browser Integrity Check**, **Managed Challenge**,
     **Super Bot Fight Mode** (select what is available in your plan)
2. **Caching → Cache Rules → Create rule** (optional but recommended)
   - Expression: `(http.request.uri.path eq "/ads.txt")`
   - Cache eligibility: **Eligible for cache**
   - Edge TTL: **1 hour**
   - Browser TTL: **1 hour**

If you have "Under Attack Mode" enabled, disable it once the site is stable;
it challenges legitimate crawlers too.

## 3. Verify from outside

```bash
for ua in "Googlebot/2.1 (+http://www.google.com/bot.html)" \
          "Mediapartners-Google" \
          "AdsBot-Google (+http://www.google.com/adsbot.html)" \
          "Google-AdSense" \
          "curl/8.5.0"; do
  printf '%-55s ' "$ua"
  curl -s -o /dev/null -w '%{http_code} %{content_type}\n' \
    -A "$ua" https://www.storybrainai.com/ads.txt
done
```

Every line must read `200 text/plain; charset=utf-8`.

Also purge the Cloudflare cache for `/ads.txt`, `/robots.txt`, and
`/sitemap.xml` after any deploy that changes them.
