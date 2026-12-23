"""Single-worker iPay card portal. No live card capture, consent signing or live payments."""
from hashlib import sha256
import json
import os
from html import escape
from services.customer_onboarding import routes, verified_scope, TERMS, VERSION
import re
import secrets
from threading import Lock
from time import time
from urllib.parse import parse_qs
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from database.config.config import settings
from providers.iveri import portal_sandbox as sandbox, portal_3ds as three
from providers.iveri.customer_card_page import customer_page
from providers.iveri.customer_cards import Identity, assertion
from services import card_accounts

HOST = "cards.pay.ithute.co.ls"
ORIGIN = "https://" + HOST
SESSION = "__Host-ipay-cards"
if settings.IVERI_LIVE_CAPTURE_ENABLED or settings.IVERI_LIVE_VAULT_KEY_HEX:
    raise RuntimeError("Unsafe card portal configuration")

key = Ed25519PrivateKey.generate()
sessions = {}
lock = Lock()


def cache(items, token, ttl=None, value=None, consume=False):
    now = time()
    digest = sha256(token.encode()).digest()
    with lock:
        for old in [k for k, v in items.items() if v[0] <= now]:
            del items[old]
        if ttl is not None:
            if len(items) >= 2048:
                raise ValueError
            items[digest] = (now + ttl, value)
        else:
            return (items.pop(digest) if consume else items[digest])[1]


def cookie(env, name):
    found = [v.strip().partition("=")[2] for v in env.get("HTTP_COOKIE", "").split(";")
             if v.strip().partition("=")[0] == name]
    return found[0] if len(found) == 1 and re.fullmatch("[0-9a-f]{64}", found[0]) else ""


def issue(name, value, age):
    return ("Set-Cookie", f"{name}={value}; Path=/; Max-Age={age}; Secure; HttpOnly; SameSite=Lax")


def resolve(secret):
    subject, sid, stamp, selected, identity = cache(sessions, secret)
    if identity is None or verified_scope(Storage, routes()[selected], subject, sid) != (
            identity.merchant, identity.application, identity.customer):
        raise ValueError
    return identity, key.sign(assertion(ORIGIN, identity, secret))


class Storage:
    @staticmethod
    def begin():
        if not os.getenv("DATABASE_URL") or not settings.DATA_ENCRYPTION_KEY:
            raise ValueError
        from database.session import SessionLocal
        return SessionLocal.begin()


def disabled(*args):
    raise ValueError


manage = customer_page(Storage, ORIGIN, resolve, key.public_key().public_bytes_raw(), disabled)
SHELL = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>My cards | iPay</title><link rel="stylesheet" href="/style.css">
<main><header><strong>iPay</strong> <span>Card management</span></header>
<section><h1>My cards</h1>{content}</section>
<footer>Live card enrollment and card payments are disabled.</footer></main></html>"""
CSS = """*{box-sizing:border-box}body{background:#f0f6f7;color:#123047;font:17px/1.55 system-ui;margin:0}
main{max-width:580px;margin:10vh auto;padding:22px}header{display:flex;align-items:center;gap:16px}
strong{font-size:32px;letter-spacing:-1.5px;color:#006857}span,footer{font-size:14px;color:#496373}
section{margin:24px 0;padding:clamp(20px,6vw,40px);background:white;border-radius:22px;border:1px solid #d9e6e8}
h1{margin:0;letter-spacing:-1px}p{margin:12px 0 25px}a,button{display:inline-block;text-decoration:none;
border:none;font:inherit;font-weight:600;background:#006857;color:white;padding:12px 19px;border-radius:10px;cursor:pointer}"""
CSS += """input:not([type=checkbox]):not([type=hidden]){display:block;width:100%;margin:6px 0 16px;
border:1px solid #859aa4;border-radius:9px;padding:12px;font:inherit}form+div{margin-top:20px}
.secondary{background:white;color:#006857;border:1px solid #006857}label{font-weight:600}"""


def login_form(activation=False):
    extra = ('<label>Setup code<input name="code" required autocomplete="one-time-code" maxlength="43"></label>'
             if activation else '')
    action = "activate" if activation else "login"
    title = "Set your iPay password" if activation else "Sign in to iPay"
    hint = "Use the setup code sent to your email and a password of at least 14 characters." if activation else (
        "Use your iPay customer email and password to manage cards or open the QA playground.")
    purpose = "new-password" if activation else "current-password"
    link = ('<a class="secondary" href="/login">Back to sign-in</a>' if activation else
            '<a class="secondary" href="/activate">Set up my password</a>')
    return f"""<h2>{title}</h2><p>{hint}</p><form method="post" action="/{action}">
<label>Email address<input name="email" required type="email" maxlength="254" autocomplete="username"></label>
{extra}<label>Password<input name="password" type="password" required
minlength="14" maxlength="128" autocomplete="{purpose}"></label>
<button>{title}</button></form><div>{link}</div>"""


def credentials(env, activation):
    if env.get("HTTP_ORIGIN") != ORIGIN:
        raise ValueError
    raw = form_body(env, 2048).decode("ascii")
    fields = parse_qs(raw, strict_parsing=True, keep_blank_values=True, max_num_fields=3, errors="strict")
    expected = {"email", "password", "code"} if activation else {"email", "password"}
    if fields.keys() != expected or any(len(v) != 1 for v in fields.values()):
        raise ValueError
    return {k: v[0] for k, v in fields.items()}


def csrf(secret, name, route):
    import hmac
    return hmac.digest(bytes.fromhex(secret), (name + repr(route) + VERSION + TERMS).encode(), "sha256").hex()


def choices(token):
    forms = []
    for name, route in routes().items():
        if route.source != "ipay":
            continue
        forms.append(f"""<form method="post" action="/onboard">
<h2>{escape(route.label)}</h2>
<input type="hidden" name="route" value="{name}">
<input type="hidden" name="csrf" value="{csrf(token, name, route)}">
<button name="open" value="yes">Open existing profile</button>
<p><label><input type="checkbox" name="agree" value="yes"> {escape(TERMS)}</label></p>
<button name="join" value="yes">Create and link profile</button></form>""")
    return ("<p>Open your iPay profile. New customers can review and accept the account link below.</p>"
            + ("".join(forms) or "<p>Onboarding is closed.</p>")
            + '<hr><form method="post" action="/logout"><button>Sign out</button></form>')


def pending_identity(digest):
    with lock:
        end, (subject, sid, stamp, selected, identity) = sessions[bytes.fromhex(digest)]
    route = routes()[selected]
    if (end <= time() or not identity or not sandbox.available(route, subject)
            or verified_scope(Storage, route, subject, sid) != (
                identity.merchant, identity.application, identity.customer)):
        raise ValueError
    return identity, subject


def form_body(env, maximum):
    if (env.get("HTTP_TRANSFER_ENCODING") or env.get("HTTP_CONTENT_ENCODING")
            or env.get("CONTENT_TYPE", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded"):
        raise ValueError
    size = int(env["CONTENT_LENGTH"])
    if not 0 < size <= maximum:
        raise ValueError
    data = env["wsgi.input"].read(size)
    if len(data) != size:
        raise ValueError
    return data


def customer_read(env, start):
    """Same-origin session reads. Never accept a customer identifier or a merchant key."""
    def reply(status, **data):
        start(status, [("Content-Type", "application/json"), ("Cache-Control", "private, no-store"),
                       ("X-Content-Type-Options", "nosniff"), ("Cross-Origin-Resource-Policy", "same-origin"),
                       ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")])
        return [json.dumps(data or {"error": "unavailable"}).encode()]

    path = env["PATH_INFO"]
    if (env.get("HTTP_HOST") != HOST or env["wsgi.url_scheme"] != "https"
            or env.get("HTTP_ORIGIN", ORIGIN) != ORIGIN
            or env.get("HTTP_SEC_FETCH_SITE", "same-origin") not in ("same-origin", "none")
            or env.get("HTTP_AUTHORIZATION") or env.get("QUERY_STRING")
            or env.get("CONTENT_LENGTH") not in (None, "", "0") or env.get("HTTP_TRANSFER_ENCODING")
            or env["REQUEST_METHOD"] != "GET"
            or path not in {"/api/v1/me/profile", "/api/v1/me/sandbox-cards", "/api/v1/me/sandbox-3ds"}):
        return reply("404 Not Found")
    token = cookie(env, SESSION)
    try:
        subject, _, _, selected, identity = cache(sessions, token)
    except KeyError:
        return reply("401 Unauthorized")
    try:
        route = routes()[selected]
        if not identity or route.source != "ipay":
            return reply("403 Forbidden")
        verified, _ = resolve(token)
        qa = sandbox.available(route, subject)
        if path == "/api/v1/me/profile":
            return reply("200 OK", linked=True, consent_version=VERSION, sandbox_access=qa)
        if not qa:
            return reply("404 Not Found")
        with Storage.begin() as db:
            link, row = sandbox.slot(db, verified, subject)
            if path == "/api/v1/me/sandbox-cards":
                saved = row is not None and row.state == "saved"
                return reply("200 OK", environment="test", state=row.state if row else "empty",
                             cards=[{"brand": "Visa", "last4": "4242"}] if saved else [],
                             consent_version=row.consent_version if saved else None)
            attempt = three.latest(db, link) if three.enabled() and row and row.state == "saved" else None
            if not attempt or attempt.revision != row.revision:
                return reply("200 OK", environment="test", state="none" if three.enabled() else "disabled")
            state = attempt.state
            if state == "issued" and time() >= attempt.started + 300:
                state = "expired"
            code = attempt.code if re.fullmatch(r"[0-9]{1,5}", attempt.code or "") else None
            return reply("200 OK", environment="test", state=state, gateway_code=code)
    except (KeyError, ValueError):
        return reply("403 Forbidden")
    except Exception:
        return reply("503 Service Unavailable")


QA_ORIGIN = "https://portal.pay.ithute.co.ls"
QA_PATH = "/api/v1/business-qa"


def qa_read(env, start):
    """Only the dedicated portal origin can request the isolated synthetic dataset."""
    import httpx

    headers = [("Content-Type", "application/json"), ("Cache-Control", "private, no-store"),
               ("X-Content-Type-Options", "nosniff"), ("Vary", "Origin")]

    def reply(status, data=None):
        start(status, headers)
        return [json.dumps(data if data is not None else {"error": "unavailable"}).encode()]

    if (os.getenv("IPAY_BUSINESS_QA") != "1" or env.get("HTTP_HOST") != HOST
            or env["wsgi.url_scheme"] != "https" or env.get("HTTP_ORIGIN") != QA_ORIGIN
            or env.get("HTTP_AUTHORIZATION") or env.get("HTTP_TRANSFER_ENCODING")
            or env.get("CONTENT_LENGTH") not in (None, "", "0") or env["REQUEST_METHOD"] != "GET"):
        return reply("404 Not Found")
    headers.extend([("Access-Control-Allow-Origin", QA_ORIGIN), ("Access-Control-Allow-Credentials", "true")])
    token = cookie(env, SESSION)
    try:
        subject, _, _, selected, identity = cache(sessions, token)
    except KeyError:
        return reply("401 Unauthorized")
    try:
        if not identity or not sandbox.available(routes()[selected], subject):
            return reply("403 Forbidden")
        resolve(token)
        query = env.get("QUERY_STRING", "")
        if len(query) > 300:
            raise ValueError
        args = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
        if any(len(v) != 1 for v in args.values()) or args.keys() - {"operation", "customer", "limit"}:
            raise ValueError
        params = {k: v[0] for k, v in args.items()}
        if params.get("operation") not in {"capabilities", "customers", "customer", "status", "methods"}:
            raise ValueError
        if "customer" in params:
            params["customer"] = str(UUID(params["customer"]))
        if "limit" in params and not re.fullmatch(r"(?:[1-9]|1[0-9]|20)", params["limit"]):
            raise ValueError
        with httpx.Client(transport=httpx.HTTPTransport(uds="/run/ipay-qa/worker.sock"),
                          base_url="http://qa.invalid", timeout=5, trust_env=False) as client:
            info = client.get("/identity")
            info.raise_for_status()
            result = client.get("/read", params={**info.json(), **params})
            if result.status_code in (404, 422):
                return reply("404 Not Found" if result.status_code == 404 else "422 Unprocessable Entity")
            result.raise_for_status()
            return reply("200 OK", result.json())
    except (KeyError, ValueError):
        return reply("403 Forbidden")
    except Exception:
        return reply("503 Service Unavailable")


def application(env, start):
    if env["PATH_INFO"] == QA_PATH:
        return qa_read(env, start)

    if env["PATH_INFO"].startswith("/api/v1/me/"):
        return customer_read(env, start)

    def respond(status, content="", location=None, cookies=(), css=False, enrollment=False):
        action = three.NEDBANK_PORTAL + "/threedsecure/EnrollmentInitial" if enrollment else "'self'"
        headers = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                   ("Content-Type", ("text/css" if css else "text/html") + "; charset=utf-8"),
                   ("Referrer-Policy", "same-origin"),
                   ("Content-Security-Policy", "default-src 'none'; style-src 'self'; frame-ancestors 'none'; "
                    f"base-uri 'none'; form-action {action}")]
        if location:
            headers.append(("Location", location))
        start(status, headers + list(cookies))
        return [(content if css else SHELL.format(content=content)).encode()]

    path, method, query = env["PATH_INFO"], env["REQUEST_METHOD"], env.get("QUERY_STRING", "")
    if (env.get("HTTP_HOST") != HOST or env["wsgi.url_scheme"] != "https"
            or path not in {three.RETURN_PATH, sandbox.PATH, "/", "/cards", "/login", "/logout", "/onboard", "/profiles", "/style.css", "/activate"}
            or query or method not in (
                ("GET", "POST") if path in (sandbox.PATH, "/login", "/activate") else
                ("POST",) if path in ("/logout", "/onboard", three.RETURN_PATH) else ("GET",))):
        return respond("404 Not Found", "Unavailable")
    try:
        if path == three.RETURN_PATH:
            if not three.enabled():
                return respond("404 Not Found", "Unavailable")
            try:
                three.finish(Storage, form_body(env, 32768), pending_identity)
                return respond("303 See Other", location=sandbox.PATH)
            except Exception:
                return respond("400 Bad Request", '<p>Unable to verify this return. Check the sandbox result '
                               'before starting another test.</p><a href="/sandbox-cards">View result</a>')
        if path == "/style.css":
            return respond("200 OK", CSS, css=True)
        token = cookie(env, SESSION)
        if path == "/logout":
            if env.get("HTTP_ORIGIN") != ORIGIN:
                raise ValueError
            if token:
                try:
                    cache(sessions, token, consume=True)
                except KeyError:
                    pass
            return respond("303 See Other", location="/cards", cookies=[issue(SESSION, "", 0)])
        if path in ("/login", "/activate"):
            activation = path == "/activate"
            if method == "GET":
                return respond("200 OK", login_form(activation))
            fields = credentials(env, activation)
            if activation:
                try:
                    card_accounts.activate(**fields)
                except ValueError:
                    return respond("400 Bad Request", "<p>Check your setup code, email and password.</p>" + login_form(True))
                return respond("303 See Other", location="/login")
            subject = card_accounts.authenticate(**fields)
            if not subject:
                return respond("401 Unauthorized", "<p>Sign-in failed. Check your details or try again later.</p>" + login_form())
            if token:
                with lock:
                    sessions.pop(sha256(token.encode()).digest(), None)
            secret = secrets.token_hex(32)
            cache(sessions, secret, 300, (subject, uuid4(), int(time()), None, None))
            return respond("303 See Other", location="/cards", cookies=[issue(SESSION, secret, 300)])
        try:
            subject, sid, stamp, selected, identity = cache(sessions, token)
        except KeyError:
            return respond("200 OK", login_form())
        if path == "/onboard":
            if (env.get("HTTP_ORIGIN") != ORIGIN or env.get("HTTP_TRANSFER_ENCODING")
                    or env.get("HTTP_CONTENT_ENCODING")
                    or env.get("CONTENT_TYPE") != "application/x-www-form-urlencoded"):
                raise ValueError
            length = int(env["CONTENT_LENGTH"])
            if not 0 < length <= 180:
                raise ValueError
            data = env["wsgi.input"].read(length)
            match = re.fullmatch(rb"route=([a-z][a-z0-9_-]{0,39})&csrf=([0-9a-f]{64})&(open=yes|agree=yes&join=yes)", data)
            if not match or len(data) != length:
                raise ValueError
            name = match[1].decode()
            route = routes()[name]
            if route.source != "ipay":
                raise ValueError
            if not secrets.compare_digest(csrf(token, name, route), match[2].decode()):
                raise ValueError
            try:
                scope = verified_scope(Storage, route, subject, sid, consent=match[3] == b"agree=yes&join=yes")
            except Exception:
                return respond("403 Forbidden", '<p>We could not verify this profile. Contact your provider.</p>'
                               '<a href="/profiles">Back to profiles</a>')
            # Rotate the cookie on profile changes without extending the original session.
            secret = secrets.token_hex(32)
            with lock:
                end, _ = sessions.pop(sha256(token.encode()).digest())
                if end <= time():
                    raise ValueError
                sessions[sha256(secret.encode()).digest()] = (end, (subject, sid, stamp, name,
                                                                   Identity(*scope, sid, stamp)))
            return respond("303 See Other", location="/cards",
                           cookies=[issue(SESSION, secret, max(1, int(end-time())))])
        if identity is None or path == "/profiles":
            return respond("200 OK", choices(token))
        if path == "/":
            return respond("303 See Other", location="/cards")
        enabled = sandbox.available(routes()[selected], subject)
        if path == sandbox.PATH:
            if not enabled:
                return respond("404 Not Found", "Unavailable")
            try:
                verified, _ = resolve(token)
                if method == "GET":
                    with Storage.begin() as db:
                        content = sandbox.form(db, verified, subject, token)
                    return respond("200 OK", content)
                if env.get("HTTP_ORIGIN") != ORIGIN:
                    raise ValueError
                body = form_body(env, 120)
                if body.endswith(b"&authenticate=yes"):
                    content = three.begin(Storage, verified, subject, token, body)
                    return respond("200 OK", content, enrollment=True)
                sandbox.change(Storage, verified, subject, token, body)
                return respond("303 See Other", location=sandbox.PATH)
            except Exception:
                return respond("400 Bad Request", '<p>Unable to update the test card. Check your profile '
                               'and sandbox settings. Allow a minute between enrollments.</p>'
                               '<a href="/sandbox-cards">Review test card</a>')
        return manage(env, start, sandbox_enabled=enabled)
    except Exception:
        return respond("400 Bad Request", '<p>Sign-in could not be verified.</p><a href="/cards">Return to iPay</a>')
