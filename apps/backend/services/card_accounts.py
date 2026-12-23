"""Local credentials for the customer host. No access to staff accounts or roles."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3
from threading import BoundedSemaphore
from time import time
from uuid import UUID, uuid4

from email_validator import validate_email, EmailNotValidError
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError

STORE = Path("/var/lib/ipay-accounts/accounts.sqlite")
HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
DUMMY = HASHER.hash(secrets.token_hex(32))
slots = BoundedSemaphore(1)


def normalize(email):
    try:
        return validate_email(email.strip(), check_deliverability=False).normalized.casefold()
    except EmailNotValidError:
        raise ValueError("Invalid email") from None


def connect():
    return sqlite3.connect(STORE.as_uri() + "?mode=rw", uri=True, timeout=3)


def invite(email, *, verified_subject=None):
    """Operator only. Supply a verified UUID for migration, never match an owner by email."""
    email = normalize(email)
    subject = str(UUID(str(verified_subject))) if verified_subject else str(uuid4())
    code = secrets.token_urlsafe(32)
    with closing(sqlite3.connect(STORE)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS accounts (
            subject TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password TEXT,
            invitation TEXT UNIQUE, expires INTEGER NOT NULL, failed INTEGER DEFAULT 0,
            blocked INTEGER DEFAULT 0, enabled INTEGER DEFAULT 1)""")
        db.execute("""INSERT INTO accounts(subject,email,invitation,expires) VALUES (?,?,?,?)
            ON CONFLICT(subject) DO UPDATE SET invitation=excluded.invitation, expires=excluded.expires
            WHERE accounts.email=excluded.email AND accounts.password IS NULL AND accounts.enabled=1""",
                   (subject, email, sha256(code.encode()).hexdigest(), int(time()) + 3600))
        if db.total_changes != 1:
            raise ValueError("Account cannot be activated")
    return code


def activate(email, password, code):
    email = normalize(email)
    if len(code) != 43 or not 14 <= len(password) <= 128 or password.isspace():
        raise ValueError
    digest = sha256(code.encode()).hexdigest()
    with closing(connect()) as db, db:
        where = "email=? AND invitation=? AND expires>? AND password IS NULL AND enabled=1"
        if not db.execute("SELECT 1 FROM accounts WHERE " + where, (email, digest, time())).fetchone():
            raise ValueError
        with slots:
            hashed = HASHER.hash(password)
        if db.execute("UPDATE accounts SET password=?,invitation=NULL,expires=0 WHERE " + where,
                      (hashed, email, digest, time())).rowcount != 1:
            raise ValueError


def authenticate(email, password):
    email = normalize(email)
    if not password or len(password) > 128 or not slots.acquire(blocking=False):
        return None
    try:
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT subject,password,failed,blocked FROM accounts
                WHERE email=? AND enabled=1 AND password IS NOT NULL""", (email,)).fetchone()
            if row and row[3] > time():
                return None
            try:
                valid = HASHER.verify(row[1] if row else DUMMY, password)
            except (VerificationError, InvalidHashError):
                valid = False
            if not row:
                return None
            if not valid:
                failures = row[2] + 1
                db.execute("UPDATE accounts SET failed=?, blocked=? WHERE subject=?",
                           (failures % 8, int(time()) + 900 if failures >= 8 else 0, row[0]))
                return None
            db.execute("UPDATE accounts SET failed=0, blocked=0 WHERE subject=?", (row[0],))
            return str(UUID(row[0]))
    finally:
        slots.release()
