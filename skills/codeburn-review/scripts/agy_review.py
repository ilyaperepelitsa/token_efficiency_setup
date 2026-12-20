"""Google Antigravity PreInvocation bridge for the shared CodeBurn collector."""

import json
import sqlite3
import sys
import time


def active_sessions(state, now):
    from periodic import RECENT

    path = state / "antigravity-activity.sqlite3"
    if not path.exists():
        return []
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1) as db:
        # A first invocation may still be initializing the private activity database.
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='activity'"
        ).fetchone():
            return []
        return db.execute(
            "SELECT 'antigravity',id,first_seen FROM activity WHERE last_seen>=?",
            (now - RECENT,),
        ).fetchall()


def boundary(payload, state, now):
    from periodic import ID, consume, disabled

    if (
        disabled()
        or not isinstance(payload, dict)
        or payload.get("hookEventName") != "PreInvocation"
    ):
        return {}
    sid = payload.get("conversationId")
    if (
        not isinstance(sid, str)
        or not ID.fullmatch(sid)
        or payload.get("parentConversationId")
        or payload.get("isSubagent")
    ):
        return {}
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(state / "antigravity-activity.sqlite3", timeout=0.25) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS activity(id TEXT PRIMARY KEY, first_seen REAL NOT NULL, last_seen REAL NOT NULL)"
        )
        db.execute(
            "INSERT INTO activity VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen",
            (sid, now, now),
        )
    text = consume(state, "antigravity", sid, now)
    return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]} if text else {}


def main():
    from periodic import state_home

    limit = 2 * 1024 * 1024
    try:
        raw = sys.stdin.buffer.read(limit + 1)
        result = (
            boundary(json.loads(raw), state_home() / "codeburn-review", time.time())
            if len(raw) <= limit
            else {}
        )
    except (OSError, sqlite3.Error, ValueError, KeyError):
        result = {}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
