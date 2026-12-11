import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash


DB_PATH = os.getenv("DATABASE_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "futevision.db"
)


def connect():
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    with closing(connect()) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT,
                google_sub TEXT UNIQUE,
                display_name TEXT,
                plan TEXT NOT NULL DEFAULT 'free',
                subscription_status TEXT NOT NULL DEFAULT 'inactive',
                stripe_customer_id TEXT UNIQUE,
                stripe_subscription_id TEXT UNIQUE,
                memory_enabled INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                last_login_at TEXT
            );

            CREATE TABLE IF NOT EXISTS chat_usage (
                user_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                requests INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, day),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS push_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                endpoint TEXT NOT NULL UNIQUE,
                p256dh TEXT NOT NULL,
                auth TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts
            USING fts5(content, content='memories', content_rowid='id');

            CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                INSERT INTO memory_fts(rowid, content) VALUES (new.id, new.content);
            END;
            CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                INSERT INTO memory_fts(memory_fts, rowid, content)
                VALUES ('delete', old.id, old.content);
            END;
            """
        )
        connection.commit()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def user_to_dict(user):
    if not user:
        return None
    return {
        "id": user["id"],
        "email": user["email"],
        "display_name": user["display_name"] or user["email"].split("@", 1)[0],
        "plan": user["plan"],
        "subscription_status": user["subscription_status"],
        "memory_enabled": bool(user["memory_enabled"]),
    }


def find_user_by_id(user_id):
    with closing(connect()) as connection:
        return connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def find_user_by_email(email):
    with closing(connect()) as connection:
        return connection.execute(
            "SELECT * FROM users WHERE email = ?", (email.strip().lower(),)
        ).fetchone()


def ensure_admin_user():
    email = "__admin__@futevision.local"
    with closing(connect()) as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
        if not user:
            cursor = connection.execute(
                """
                INSERT INTO users(
                    email, password_hash, display_name, plan, subscription_status,
                    memory_enabled, created_at, last_login_at
                ) VALUES (?, NULL, ?, 'pro', 'admin', 0, ?, ?)
                """,
                (email, "Administrador", now_iso(), now_iso()),
            )
            user_id = cursor.lastrowid
            connection.commit()
        else:
            user_id = user["id"]
        return connection.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
        ).fetchone()


def create_user(email, password, display_name=None):
    email = email.strip().lower()
    if email == "__admin__@futevision.local":
        raise sqlite3.IntegrityError("Email reservado.")
    with closing(connect()) as connection:
        cursor = connection.execute(
            """
            INSERT INTO users(email, password_hash, display_name, created_at, last_login_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                email,
                generate_password_hash(password),
                (display_name or "").strip() or None,
                now_iso(),
                now_iso(),
            ),
        )
        connection.commit()
        return connection.execute(
            "SELECT * FROM users WHERE id = ?", (cursor.lastrowid,)
        ).fetchone()


def verify_password(email, password):
    user = find_user_by_email(email)
    if not user or not user["password_hash"]:
        return None
    if not check_password_hash(user["password_hash"], password):
        return None
    with closing(connect()) as connection:
        connection.execute(
            "UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso(), user["id"])
        )
        connection.commit()
    return find_user_by_id(user["id"])


def upsert_google_user(profile):
    sub = str(profile["sub"])
    email = profile["email"].strip().lower()
    display_name = profile.get("name") or profile.get("given_name")
    with closing(connect()) as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE google_sub = ? OR email = ?", (sub, email)
        ).fetchone()
        if user:
            connection.execute(
                """
                UPDATE users
                SET google_sub = ?, display_name = COALESCE(display_name, ?), last_login_at = ?
                WHERE id = ?
                """,
                (sub, display_name, now_iso(), user["id"]),
            )
        else:
            connection.execute(
                """
                INSERT INTO users(email, google_sub, display_name, created_at, last_login_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (email, sub, display_name, now_iso(), now_iso()),
            )
        connection.commit()
        return connection.execute(
            "SELECT * FROM users WHERE google_sub = ?", (sub,)
        ).fetchone()


def increment_daily_usage(user_id, limit=None):
    today = date.today().isoformat()
    with closing(connect()) as connection:
        connection.execute(
            """
            INSERT INTO chat_usage(user_id, day, requests) VALUES (?, ?, 0)
            ON CONFLICT(user_id, day) DO NOTHING
            """,
            (user_id, today),
        )
        count = connection.execute(
            "SELECT requests FROM chat_usage WHERE user_id = ? AND day = ?",
            (user_id, today),
        ).fetchone()["requests"]
        if limit is not None and count >= limit:
            connection.rollback()
            return False, count
        connection.execute(
            "UPDATE chat_usage SET requests = requests + 1 WHERE user_id = ? AND day = ?",
            (user_id, today),
        )
        connection.commit()
        return True, count + 1


def usage_today(user_id):
    with closing(connect()) as connection:
        row = connection.execute(
            "SELECT requests FROM chat_usage WHERE user_id = ? AND day = ?",
            (user_id, date.today().isoformat()),
        ).fetchone()
        return row["requests"] if row else 0


def refund_daily_usage(user_id):
    with closing(connect()) as connection:
        connection.execute(
            """
            UPDATE chat_usage SET requests = MAX(0, requests - 1)
            WHERE user_id = ? AND day = ? AND requests > 0
            """,
            (user_id, date.today().isoformat()),
        )
        connection.commit()


def set_memory_enabled(user_id, enabled):
    with closing(connect()) as connection:
        connection.execute(
            "UPDATE users SET memory_enabled = ? WHERE id = ?", (int(enabled), user_id)
        )
        connection.commit()


def add_memory(user_id, content):
    clean = " ".join(content.split())[:1800]
    if not clean:
        return
    with closing(connect()) as connection:
        connection.execute(
            "INSERT INTO memories(user_id, content, created_at) VALUES (?, ?, ?)",
            (user_id, clean, now_iso()),
        )
        connection.commit()


def retrieve_memories(user_id, query, limit=4):
    terms = sorted(
        {term.lower() for term in query.replace("ç", "c").split() if len(term) >= 3},
        key=len,
        reverse=True,
    )[:6]
    if not terms:
        return []
    match = " OR ".join(f'"{term.replace(chr(34), "")}"' for term in terms)
    with closing(connect()) as connection:
        try:
            rows = connection.execute(
                """
                SELECT m.content FROM memory_fts
                JOIN memories m ON m.id = memory_fts.rowid
                WHERE memory_fts MATCH ? AND m.user_id = ?
                ORDER BY bm25(memory_fts) LIMIT ?
                """,
                (match, user_id, limit),
            ).fetchall()
        except sqlite3.DatabaseError:
            rows = []
        if not rows:
            rows = connection.execute(
                "SELECT content FROM memories WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [row["content"] for row in rows]


def delete_memories(user_id):
    with closing(connect()) as connection:
        connection.execute("DELETE FROM memories WHERE user_id = ?", (user_id,))
        connection.commit()


def set_stripe_customer(user_id, customer_id):
    with closing(connect()) as connection:
        connection.execute(
            "UPDATE users SET stripe_customer_id = ? WHERE id = ?", (customer_id, user_id)
        )
        connection.commit()


def update_subscription(customer_id, subscription_id, status):
    active = status in ("active", "trialing")
    with closing(connect()) as connection:
        connection.execute(
            """
            UPDATE users
            SET stripe_subscription_id = ?, subscription_status = ?, plan = ?
            WHERE stripe_customer_id = ?
            """,
            (subscription_id, status, "pro" if active else "free", customer_id),
        )
        connection.commit()


def save_push_subscription(user_id, subscription):
    endpoint = subscription["endpoint"]
    keys = subscription["keys"]
    with closing(connect()) as connection:
        connection.execute(
            """
            INSERT INTO push_subscriptions(user_id, endpoint, p256dh, auth, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(endpoint) DO UPDATE SET
                user_id = excluded.user_id,
                p256dh = excluded.p256dh,
                auth = excluded.auth
            """,
            (user_id, endpoint, keys["p256dh"], keys["auth"], now_iso()),
        )
        connection.commit()


def remove_push_subscription(user_id, endpoint=None):
    with closing(connect()) as connection:
        if endpoint:
            connection.execute(
                "DELETE FROM push_subscriptions WHERE user_id = ? AND endpoint = ?",
                (user_id, endpoint),
            )
        else:
            connection.execute("DELETE FROM push_subscriptions WHERE user_id = ?", (user_id,))
        connection.commit()


def all_push_subscriptions():
    with closing(connect()) as connection:
        return connection.execute(
            "SELECT user_id, endpoint, p256dh, auth FROM push_subscriptions"
        ).fetchall()
