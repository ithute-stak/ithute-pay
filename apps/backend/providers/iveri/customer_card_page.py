"""Customer-only WSGI application for a dedicated HTTPS origin. Unmounted by default."""
import base64
from hashlib import sha256
from html import escape
from hmac import compare_digest
import re

from .capture_page import capture_page
from .customer_cards import approve, authenticate, cards, pending, remove
from .live_capture import TERMS, _keys

_STYLE = """
*{box-sizing:border-box}body{font:16px/1.55 system-ui,sans-serif;color:#102b42;background:#f3f6fa;margin:0}
main{max-width:620px;margin:5vh auto;padding:22px}b{font-size:22px;color:#096562}
h1{font-size:32px;margin-bottom:0;letter-spacing:-1px}p{margin-top:6px;color:#435d72}
article,section{padding:22px;border-radius:16px;background:white;border:1px solid #d9e2eb;margin:16px 0}
h2{font-size:20px;margin:0 0 10px}button,a{display:inline-block;border:none;border-radius:9px;
background:#096562;color:white;font:inherit;font-weight:600;padding:11px 17px;cursor:pointer}
button[name=remove]{background:#fff0ee;color:#9c311d}label{display:block;margin-bottom:18px}
input{width:18px;height:18px;accent-color:#096562}strong{font-size:21px;letter-spacing:1px}
"""
_HASH = base64.b64encode(sha256(_STYLE.encode()).digest()).decode()


def _render(items, used, csrf, enabled, sandbox_enabled=False):
    sandbox = '<p><a href="/sandbox-cards">Manage sandbox card</a></p>' if sandbox_enabled else ""
    hidden = f'<input type="hidden" name="csrf" value="{csrf}">'
    blocks = []
    for ref, label, resume in items:
        link = '<a href="/save-card">Enter card details</a>' if resume and enabled else ""
        blocks.append(f"""<article><strong>{escape(label)}</strong>
<p>Removing this entry withdraws consent and deletes any saved token from iPay.</p>
<form method="post">{hidden}{link}
<button name="remove" value="{ref}">Remove and revoke</button></form></article>""")
    if not blocks:
        blocks.append("<article>No cards saved yet.</article>")
    action = "<p>Card enrollment is currently closed.</p>"
    if enabled and not used:
        action = f"""<form method="post">{hidden}
<label><input type="checkbox" required name="agree" value="yes"> {escape(TERMS)}</label>
<button name="approve" value="yes">Approve and add card</button></form>"""
    elif enabled:
        action = "<p>Sign in again to approve another card.</p>"
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>My cards | iPay</title>
<style>{_STYLE}</style><main><b>iPay</b> · <a href="/profiles">My profiles</a><h1>My cards</h1>
<p>Payments are disabled. Saved cards remain under review.</p>{sandbox}
{''.join(blocks)}<section><h2>Add a card</h2>{action}</section></main></html>"""


def customer_page(sessions, origin, resolve, verification_key, sign):
    def identify(cookie):
        return authenticate(origin, cookie, resolve, verification_key)

    capture = capture_page(sessions, origin, lambda cookie: pending(sessions, identify(cookie)[0]))

    def page(env, start_response, *, sandbox_enabled=False):
        def reply(status, body, location=None):
            headers = [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store"),
                       ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin"),
                       ("Strict-Transport-Security", "max-age=31536000"),
                       ("Content-Security-Policy", "default-src 'none'; base-uri 'none'; "
                        f"style-src 'sha256-{_HASH}'; form-action 'self'; frame-ancestors 'none'")]
            if location:
                headers.append(("Location", location))
            start_response(status, headers)
            return [body.encode()]

        if env.get("PATH_INFO") == "/save-card":
            return capture(env, start_response)
        if (env.get("wsgi.url_scheme") != "https" or "https://" + env.get("HTTP_HOST", "") != origin
                or env.get("PATH_INFO") != "/cards" or env.get("QUERY_STRING")):
            return reply("404 Not Found", "Unavailable")
        try:
            identity, csrf = identify(env.get("HTTP_COOKIE", ""))
        except Exception:
            return reply("401 Unauthorized", "Sign in again to manage your cards.")
        try:
            if env["REQUEST_METHOD"] == "GET":
                try:
                    _keys()
                    enabled = True
                except ValueError:
                    enabled = False
                return reply("200 OK", _render(*cards(sessions, identity), csrf, enabled, sandbox_enabled))
            if (env["REQUEST_METHOD"] != "POST" or env.get("HTTP_ORIGIN") != origin
                    or env.get("CONTENT_TYPE") != "application/x-www-form-urlencoded"
                    or env.get("HTTP_TRANSFER_ENCODING") or env.get("HTTP_CONTENT_ENCODING")):
                raise ValueError
            length = int(env["CONTENT_LENGTH"])
            if not 0 < length <= 128:
                raise ValueError
            data = env["wsgi.input"].read(length)
            match = re.fullmatch(rb"csrf=([0-9a-f]{64})&(?:agree=yes&approve=yes|remove=([0-9a-f-]{36}))", data)
            if not match or len(data) != length or not compare_digest(match[1], csrf.encode()):
                raise ValueError
            if match[2]:
                remove(sessions, identity, match[2].decode())
                return reply("303 See Other", "", "/cards")
            approve(sessions, identity, sign)
            return reply("303 See Other", "", "/save-card")
        except Exception:
            return reply("400 Bad Request", "Could not update your cards. Review your cards before trying again.")
    return page
