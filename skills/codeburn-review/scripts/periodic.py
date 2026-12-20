"""Collect real CodeBurn session snapshots off the hook path and deliver one review per interval."""

import json
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time
from datetime import datetime, timezone

import review

INTERVAL = 15 * 60
RETRY = 3 * 60
RECENT = 2 * 60
ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.I)
ACTIONS = ("batch", "trim-context", "event-wait", "narrow-read", "other", "keep")
PROVIDERS = ("claude", "codex", "antigravity")
NATIVE_FIELDS = (
    "calls",
    "inputTokens",
    "outputTokens",
    "cacheReadTokens",
    "cacheWriteTokens",
)


def state_home():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")


@contextmanager
def collector_lock(state):
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "collector.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def active_sessions(path, now):
    if not path.exists():
        return []
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1) as db:
        if db.execute("SELECT value FROM settings WHERE key='mode'").fetchone() != (
            "report",
        ):
            return []
        return db.execute(
            """
            SELECT harness,id,first_seen FROM session WHERE last_seen>=?
            AND EXISTS (SELECT 1 FROM event WHERE event.session=session.id AND worker=0 AND ts>=?)
        """,
            (now - RECENT, now - RECENT),
        ).fetchall()


def report_name(provider, sid):
    if provider not in PROVIDERS or not ID.fullmatch(sid):
        raise ValueError("unknown session identity")
    return f"{provider}-{sid}.json"


def last_report(state, provider, sid):
    name = report_name(provider, sid)
    for location in ("inbox", "delivered"):
        try:
            return json.loads((state / location / name).read_bytes())
        except FileNotFoundError:
            continue
    return None


def publish(state, provider, sid, record):
    for directory in (state / "inbox", state / "delivered"):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = state / "inbox" / report_name(provider, sid)
    write_json(target, record)


def write_json(target, record):
    with tempfile.NamedTemporaryFile(
        dir=target.parent, mode="w", delete=False
    ) as handle:
        json.dump(record, handle, separators=(",", ":"))
    os.replace(handle.name, target)


def record_action(state, provider, sid, action):
    if action not in ACTIONS:
        raise ValueError("unknown adjustment")
    name = report_name(provider, sid)
    delivered = state / "delivered" / name
    if not delivered.exists():
        raise ValueError("no delivered CodeBurn review for this session")
    record = json.loads(delivered.read_bytes())
    root = state / "actions"
    root.mkdir(mode=0o700, exist_ok=True)
    write_json(root / name, {"checked": record["checked"], "action": action})


def prior_action(state, provider, sid, prior):
    if prior:
        try:
            action = json.loads(
                (state / "actions" / report_name(provider, sid)).read_bytes()
            )
        except FileNotFoundError:
            return None
        if action["checked"] == prior["checked"] and action["action"] in ACTIONS:
            return action["action"]
    return None


def consume(state, provider, sid, now):
    """Called at an active main tool/prompt boundary. A rename claims the report exactly once."""
    if not ID.fullmatch(sid) or provider not in PROVIDERS:
        return ""
    name = report_name(provider, sid)
    path = state / "delivered" / name
    try:
        os.replace(state / "inbox" / name, path)
    except FileNotFoundError:
        return ""
    record = json.loads(path.read_bytes())
    return record["message"] if now - record["checked"] < INTERVAL else ""


def transcript(home, provider, sid):
    if provider == "codex":
        base = Path(os.environ.get("CODEX_HOME") or home / ".codex") / "sessions"
        pattern = f"????/??/??/*-{sid}.jsonl"
    else:
        base = (
            Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "projects"
        )
        pattern = f"*/{sid}.jsonl"
    matches = list(base.glob(pattern))
    if len(matches) != 1:
        return None
    return review.resolve(provider, sid, matches[0])


def native_rows(provider):
    result = subprocess.run(
        [
            "codeburn",
            "sessions",
            "--period",
            "today",
            "--provider",
            provider,
            "--format",
            "json",
        ],
        check=True,
        capture_output=True,
        timeout=75,
    )
    rows = json.loads(result.stdout)
    if not isinstance(rows, list):
        raise ValueError("unexpected CodeBurn session format")
    return rows


def agy_window(native, prior, now):
    window = {"scope": "CodeBurn conversation counter deltas", "data_complete": False}
    if not native or not prior or not prior.get("native"):
        return window
    before = prior["native"]
    elapsed = now - prior["checked"]
    if (
        not 0 < elapsed <= INTERVAL + RECENT
        or datetime.fromtimestamp(now).date()
        != datetime.fromtimestamp(prior["checked"]).date()
    ):
        return window
    if any(
        k not in before or k not in native or native[k] < before[k]
        for k in NATIVE_FIELDS
    ):
        return window
    labels = ("responses", "new_input", "output", "cached", "cache_write")
    window.update(
        current={
            label: native[k] - before[k] for label, k in zip(labels, NATIVE_FIELDS)
        },
        previous=prior.get("current"),
        data_complete=True,
        seconds=elapsed,
    )
    return window


def largest_task_log(sid, now):
    """File sizes only, once per review. A log's disk size is independent of model usage."""
    if not ID.fullmatch(sid):
        return None
    folder = Path.home() / ".gemini/antigravity-cli/brain" / sid / ".system_generated/tasks"
    try:
        with os.scandir(folder) as entries:
            files = (e.stat(follow_symlinks=False) for e in entries
                     if e.name.startswith("task-") and e.name.endswith(".log") and e.is_file(follow_symlinks=False))
            return max((s.st_size for s in files if now - INTERVAL < s.st_mtime <= now), default=None)
    except OSError:
        return None


def make_report(provider, sid, path, row, now, prior, issue, action=None):
    end = datetime.fromtimestamp(now, timezone.utc)
    window = review.compare(provider, path, end) if path else {}
    native = None
    if row and isinstance(row.get("calls"), int):
        native = {k: row[k] for k in NATIVE_FIELDS if isinstance(row.get(k), int)}
    if provider == "antigravity":
        window = agy_window(native, prior, now)
    current, previous = window.get("current"), window.get("previous")
    contexts = window.get("largest_contexts") or []
    largest = max((r["context"] for r in contexts), default=0)
    message = "[codeburn-review] "
    if native is None:
        message += f"Native CodeBurn session usage unmeasured ({issue or 'session absent from today’s scan'}). "
    else:
        message += f"CodeBurn sessions today: {native['calls']} calls for this {provider} session. "
    if provider == "antigravity" and current:
        message += (
            f"In the last {window['seconds'] / 60:.1f} min CodeBurn added {current['responses']} calls, "
            f"{current['new_input']:,} input, {current['cached']:,} cache reads, "
            f"{current['cache_write']:,} cache writes and {current['output']:,} output tokens. "
        )
        if previous:
            message += f"The prior interval had {previous['responses']} calls and {previous['new_input']:,} input tokens. "
    elif current and previous:
        message += (
            f"Previous → latest 15 min: {previous['responses']} → {current['responses']} responses, "
            f"{previous['new_input']:,} → {current['new_input']:,} new input, "
            f"{previous['cached']:,} → {current['cached']:,} cache reads, "
            f"{previous['output']:,} → {current['output']:,} output. "
        )
    if (
        provider != "antigravity"
        and current
        and previous
        and (current["cache_write"] or previous["cache_write"])
    ):
        message += (
            f"Cache writes: {previous['cache_write']:,} → {current['cache_write']:,}. "
        )
    if not window.get("data_complete"):
        message += (
            "A comparable native interval is unmeasured. "
            if provider == "antigravity"
            else "Transcript windows are incomplete. "
        )
    choice = "compare accepted work"
    log_bytes = largest_task_log(sid, now) if provider == "antigravity" else None
    if native and window.get("data_complete") and current:
        if largest >= 200000:
            choice = "shorten the active context at a safe handoff"
        elif current["responses"] >= 30 and largest >= 100000:
            choice = "batch independent tool calls"
    if log_bytes and log_bytes >= 1 << 20:
        message += f"Largest recently updated task log on disk was {log_bytes / (1 << 20):.1f} MiB. "
        choice = "list matching paths first (grep -l), then read selected fields"
    if prior and prior.get("native") and now - prior["checked"] <= 2 * INTERVAL:
        if action:
            message += f"Prior recorded action: {action}. Verify its effect against comparable accepted work. "
        else:
            message += "Prior review has no recorded action. Verify what changed against accepted work. "
    message += (
        f"Consider: {choice}. Apply one warranted change and check the next window, or keep a justified "
        f"workflow. Record the decision with codeburn-review action CHOICE --provider {provider} "
        f"--session {sid} (batch, trim-context, event-wait, narrow-read, other, keep)."
    )
    return dict(
        provider=provider,
        session=sid,
        checked=now,
        native=native,
        current=current,
        previous=previous,
        data_complete=bool(window.get("data_complete")),
        scope=window.get("scope"),
        interval_seconds=window.get("seconds"),
        prior_action=action,
        largest_context=largest,
        largest_task_log_bytes=log_bytes,
        suggestion=choice,
        message=message,
    )


def native_sessions(provider):
    try:
        return {
            r.get("sessionId"): r
            for r in native_rows(provider)
            if isinstance(r, dict) and r.get("provider") == provider
        }, ""
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return {}, type(error).__name__


def check(provider, sid, path, now, state=None):
    if provider == "antigravity":
        if not sid or path:
            raise ValueError("Antigravity uses --session with its conversation UUID")
        actual = sid
    else:
        if path:
            path = review.resolve(provider, sid, path)
        elif sid:
            report_name(provider, sid)
            path = transcript(Path.home(), provider, sid)
        if not path:
            raise ValueError(
                "main transcript not found; supply the current --transcript or --session"
            )
        if provider == "codex":
            with path.open() as stream:
                actual = json.loads(stream.readline())["payload"]["id"]
        else:
            actual = path.stem
    if sid and actual != sid:
        raise ValueError("transcript and requested session differ")
    report_name(provider, actual)
    prior = last_report(state, provider, actual) if state else None
    if prior and prior["native"] and now - prior["checked"] < INTERVAL:
        consume(state, provider, actual, now)
        return prior
    rows, issue = native_sessions(provider)
    action = prior_action(state, provider, actual, prior) if state else None
    record = make_report(
        provider, actual, path, rows.get(actual), now, prior, issue, action
    )
    if state:
        publish(state, provider, actual, record)
        consume(state, provider, actual, now)
    return record


def collect(active, state, now, home=None):
    home = home or Path.home()
    due = {}
    for provider, sid, first_seen in active:
        if (
            provider not in PROVIDERS
            or not ID.fullmatch(sid)
            or now - first_seen < INTERVAL
        ):
            continue
        prior = last_report(state, provider, sid)
        if prior and now - prior["checked"] < (INTERVAL if prior["native"] else RETRY):
            continue
        try:
            path = (
                None if provider == "antigravity" else transcript(home, provider, sid)
            )
        except ValueError as error:
            if str(error).startswith("worker rollout"):
                continue
            path = None
        except OSError:
            path = None
        due.setdefault(provider, []).append((sid, path, prior))
    for provider, batch in due.items():
        rows, issue = native_sessions(provider)
        for sid, path, prior in batch:
            action = prior_action(state, provider, sid, prior)
            record = make_report(
                provider, sid, path, rows.get(sid), now, prior, issue, action
            )
            publish(state, provider, sid, record)


def disabled():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return os.environ.get("CODEBURN_REVIEW_DISABLED") == "1" or any(
        (config / name / "disabled").exists()
        for name in ("agent-watchdog", "codeburn-review")
    )


def run_collector():
    from agy_review import active_sessions as active_antigravity

    if disabled():
        return
    now = time.time()
    root = state_home()
    state = root / "codeburn-review"
    active = active_sessions(root / "agent-watchdog/watchdog.sqlite3", now)
    active.extend(active_antigravity(state, now))
    if active:
        with collector_lock(state):
            collect(active, state, time.time())


if __name__ == "__main__":
    run_collector()
