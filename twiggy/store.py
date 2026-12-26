"""Durable user state. Keep transactions short and never await a network call inside one."""
import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .catalog import Profile, RuleError


def db_path():
    return Path(os.getenv("TWIGGY_DB", "var/twiggy.db"))


def init():
    db_path().parent.mkdir(parents=True, exist_ok=True)
    with transaction(False) as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, email TEXT UNIQUE, password TEXT,
          profile TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sessions(
          digest TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users,
          expires REAL NOT NULL, dialogue TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS invitations(
          uid INTEGER PRIMARY KEY REFERENCES users, secret TEXT UNIQUE NOT NULL,
          session TEXT NOT NULL REFERENCES sessions(digest) ON DELETE CASCADE,
          expires REAL NOT NULL, policy TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS lines(
          uid INTEGER NOT NULL REFERENCES users, dish TEXT NOT NULL,
          qty INTEGER NOT NULL CHECK(qty BETWEEN 1 AND 50), PRIMARY KEY(uid,dish));
        CREATE TABLE IF NOT EXISTS previews(
          uid INTEGER PRIMARY KEY REFERENCES users, digest TEXT NOT NULL,
          revision INTEGER NOT NULL, expires REAL NOT NULL, stage INTEGER NOT NULL,
          snapshot TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(
          id TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users,
          created REAL NOT NULL, snapshot TEXT NOT NULL, cancelled REAL);
        CREATE INDEX IF NOT EXISTS by_user ON orders(uid,created DESC);
        """)


@contextmanager
def transaction(write=True):
    db = sqlite3.connect(db_path(), isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def password_hash(password, salt):
    key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**15,
                         r=8, p=2, maxmem=64*1024*1024)
    return salt + "." + key.hex()


def issue(db, uid):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires<=?", (time.time(),))
    db.execute("INSERT INTO sessions(digest,uid,expires) VALUES(?,?,?)",
               (digest(token), uid, time.time() + 86400))
    return token


def register(profile: Profile, email=None, password=None):
    encoded = password_hash(password, secrets.token_hex(16)) if email else None
    with transaction() as db:
        try:
            uid = db.execute("INSERT INTO users(email,password,profile) VALUES(?,?,?)",
                             (email, encoded, profile.model_dump_json())).lastrowid
        except sqlite3.IntegrityError as exc:
            raise RuleError("That email is already registered.") from exc
        return issue(db, uid)


def login(email, password):
    with transaction(False) as db:
        row = db.execute("SELECT id,password FROM users WHERE email=?", (email,)).fetchone()
    salt = row["password"].split(".")[0] if row else secrets.token_hex(16)
    candidate = password_hash(password, salt)
    if not row or not secrets.compare_digest(candidate, row["password"]):
        raise RuleError("Invalid credentials.")
    with transaction() as db:
        return issue(db, row["id"])


def identify(token):
    with transaction(False) as db:
        row = db.execute("SELECT uid FROM sessions WHERE digest=? AND expires>?",
                         (digest(token), time.time())).fetchone()
        return row["uid"] if row else None


def profile_json(db, uid) -> str:
    row = db.execute("SELECT profile FROM users WHERE id=?", (uid,)).fetchone()
    return row["profile"]


def profile(db, uid):
    return Profile.model_validate_json(profile_json(db, uid))


def invalidate(db, uid, *, guest_add=False):
    if not guest_add:
        db.execute("DELETE FROM invitations WHERE uid=?", (uid,))
    db.execute("UPDATE users SET revision=revision+1 WHERE id=?", (uid,))
    db.execute("DELETE FROM previews WHERE uid=?", (uid,))
    db.execute("UPDATE sessions SET dialogue='{}' WHERE uid=?", (uid,))


def update_profile(uid, p):
    with transaction() as db:
        if profile(db, uid) != p:
            db.execute("UPDATE users SET profile=? WHERE id=?", (p.model_dump_json(), uid))
            db.execute("DELETE FROM lines WHERE uid=?", (uid,))
            invalidate(db, uid)
    return p


def purge_expired_previews(db, uid):
    db.execute("DELETE FROM previews WHERE uid=? AND expires<=?", (uid, time.time()))


def dialogue(token, state=None):
    with transaction(state is not None) as db:
        if state is None:
            row = db.execute(
                "SELECT dialogue FROM sessions WHERE digest=? AND expires>?",
                (digest(token), time.time()),
            ).fetchone()
            return json.loads(row[0]) if row else {}
        db.execute("UPDATE sessions SET dialogue=? WHERE digest=?", (json.dumps(state), digest(token)))


def dialogue_if_profile_unchanged(token, state, expected_profile_json: str) -> bool:
    """Persist dialogue state only if the session is valid and the profile did not change."""
    with transaction(True) as db:
        row = db.execute(
            """SELECT s.uid, u.profile FROM sessions s
               JOIN users u ON u.id = s.uid
               WHERE s.digest=? AND s.expires>?""",
            (digest(token), time.time()),
        ).fetchone()
        if not row or row["profile"] != expected_profile_json:
            return False
        db.execute("UPDATE sessions SET dialogue=? WHERE digest=?", (json.dumps(state), digest(token)))
        return True
