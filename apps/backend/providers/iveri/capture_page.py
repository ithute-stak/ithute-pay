"""Isolated WSGI capture page. Intentionally unmounted in the shared application.

Deploy only behind a dedicated HTTPS origin, authenticated customer sessions,
body logging disabled throughout, bounded reads and a trusted consent issuer.
"""
from urllib.parse import urlsplit

from .live_capture import TERMS, _keys, capture


def capture_page(sessions, origin, authenticated_consent):
    """Callback must validate the session and return its server-held (enrollment, signature)."""
    url = urlsplit(origin)
    host = (url.hostname or "") + (f":{url.port}" if url.port else "")
    if url.scheme != "https" or not url.hostname or origin != "https://" + host:
        raise ValueError("Dedicated HTTPS origin required")

    def page(env, start_response):
        def respond(status, body):
            start_response(status, [
                ("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store"),
                ("Content-Security-Policy", "default-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"),
                ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin"),
                ("Strict-Transport-Security", "max-age=31536000")])
            return [body.encode()]

        try:
            _keys()
            if (env["wsgi.url_scheme"] != "https" or env["HTTP_HOST"] != host
                    or env["PATH_INFO"] != "/save-card" or env.get("QUERY_STRING")):
                raise ValueError
            method = env["REQUEST_METHOD"]
            if method == "POST" and (env.get("HTTP_ORIGIN") != origin
                    or env.get("CONTENT_TYPE") != "application/x-www-form-urlencoded"
                    or env.get("HTTP_TRANSFER_ENCODING") or env.get("HTTP_CONTENT_ENCODING")):
                raise ValueError
            e, signature = authenticated_consent(env.get("HTTP_COOKIE", ""))
            if method == "GET":
                return respond("200 OK", f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Save a card | iPay</title><main><h1>Save a card</h1>
<form method="post" action="/save-card" autocomplete="off">
<input type="hidden" name="enrollment" value="{e.enrollment}">
<p><label>Card number <input type="password" inputmode="numeric" name="pan"
 minlength="12" maxlength="19" required></label></p>
<p><label>Expiry (MMYY) <input inputmode="numeric" name="expiry" maxlength="4" required></label></p>
<p><label><input type="checkbox" name="agree" value="yes" required> {TERMS}</label></p>
<button>Save card securely</button></form><p><a href="/cards">Back to my cards</a></p></main></html>""")
            if method == "POST":
                length = int(env["CONTENT_LENGTH"])
                if 0 < length <= 128:
                    body = env["wsgi.input"].read(length)
                    if len(body) == length and capture(sessions, e, signature, body):
                        return respond("200 OK", 'Card token received for review. No payment was made. <a href="/cards">View my cards</a>')
        except Exception:
            pass
        return respond("400 Bad Request", "Card enrollment unavailable. Contact support.")
    return page
