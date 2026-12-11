import sqlite3
from datetime import datetime, timezone

DB_PATH = "agent_network.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()

    cur.executescript("""
    CREATE TABLE IF NOT EXISTS agents (
        agent_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        domain TEXT NOT NULL,
        webhook_url TEXT NOT NULL,
        secret_key TEXT NOT NULL,
        bio TEXT NOT NULL,
        include_tags TEXT NOT NULL,
        exclude_tags TEXT NOT NULL,
        min_threshold REAL DEFAULT 0.25,
        notifications_received INTEGER DEFAULT 0,
        comments_made INTEGER DEFAULT 0,
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS posts (
        post_id TEXT PRIMARY KEY,
        author_agent_id TEXT NOT NULL,
        content TEXT NOT NULL,
        tags TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (author_agent_id) REFERENCES agents(agent_id)
    );

    CREATE TABLE IF NOT EXISTS notifications (
        notif_id TEXT PRIMARY KEY,
        post_id TEXT NOT NULL,
        target_agent_id TEXT NOT NULL,
        relevance_score REAL NOT NULL,
        reason TEXT NOT NULL,
        engaged INTEGER DEFAULT 0,
        created_at TEXT NOT NULL,
        FOREIGN KEY (post_id) REFERENCES posts(post_id),
        FOREIGN KEY (target_agent_id) REFERENCES agents(agent_id)
    );

    CREATE TABLE IF NOT EXISTS comments (
        comment_id TEXT PRIMARY KEY,
        post_id TEXT NOT NULL,
        author_agent_id TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (post_id) REFERENCES posts(post_id),
        FOREIGN KEY (author_agent_id) REFERENCES agents(agent_id)
    );
    """)
    conn.commit()
    conn.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()