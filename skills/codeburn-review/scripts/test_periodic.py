import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import periodic

SID = "12345678-1234-4321-8888-0123456789ab"
OTHER = "12345678-1234-4321-8888-0123456789ac"
NOW = 1800000000


class PeriodicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.state = self.home / "review"
        self.rollout = (
            self.home / ".codex/sessions/2026/12/10" / ("rollout-" + SID + ".jsonl")
        )
        self.rollout.parent.mkdir(parents=True)
        self.write_rollout()

    def write_rollout(self, source="cli"):
        records = [{"type": "session_meta", "payload": {"id": SID, "source": source}}]
        for i in range(48):
            records.append(
                {
                    "type": "token_usage_record",
                    "timestamp": datetime.fromtimestamp(
                        NOW - 60 + i, timezone.utc
                    ).isoformat(),
                    "payload": {
                        "response_id": str(i),
                        "usage": {
                            "input_tokens": 125000,
                            "cached_input_tokens": 120000,
                            "output_tokens": 30,
                        },
                    },
                }
            )
        self.rollout.write_text("".join(json.dumps(r) + "\n" for r in records))

    def tick(self, now=NOW, since=NOW - 901):
        periodic.collect([("codex", SID, since)], self.state, now, home=self.home)

    def test_due_check_uses_native_row_once_and_rechecks_prior_adjustment(self):
        rows = [
            {
                "provider": "codex",
                "sessionId": OTHER,
                "calls": 9999,
                "title": "private",
            },
            {"provider": "codex", "sessionId": SID, "calls": 55, "title": "private"},
        ]
        with patch.object(periodic, "native_rows", return_value=rows) as query:
            self.tick(since=NOW - 899)
            query.assert_not_called()
            self.tick()
            self.tick(NOW + 899)
            self.assertEqual(query.call_count, 1)
            first = periodic.last_report(self.state, "codex", SID)
            self.assertEqual(first["native"]["calls"], 55)
            self.assertEqual(first["current"]["responses"], 48)
            self.assertNotIn("private", json.dumps(first))
            self.assertIn("batch", first["message"].lower())
            self.assertTrue(periodic.consume(self.state, "codex", SID, NOW))
            self.assertFalse(periodic.consume(self.state, "codex", SID, NOW))
            periodic.record_action(self.state, "codex", SID, "batch")
            self.tick(NOW + 900)
            second = periodic.last_report(self.state, "codex", SID)
            self.assertEqual(query.call_count, 2)
            self.assertEqual(second["prior_action"], "batch")
            self.assertIn("batch", second["message"])
            self.assertIn("prior", second["message"].lower())
            self.assertEqual(second["previous"]["responses"], 48)

    def test_missing_native_data_is_unmeasured_and_retried(self):
        with patch.object(periodic, "native_rows", return_value=[]) as query:
            self.tick()
            first = periodic.last_report(self.state, "codex", SID)
            self.assertIsNone(first["native"])
            self.assertIn("unmeasured", first["message"].lower())
            self.tick(NOW + 59)
            self.assertEqual(query.call_count, 1)
            self.tick(NOW + periodic.RETRY)
            self.assertEqual(query.call_count, 2)

    def test_explicit_check_queries_codeburn_and_keeps_day_and_window_separate(self):
        with patch.object(
            periodic,
            "native_rows",
            return_value=[{"sessionId": SID, "provider": "codex", "calls": 55}],
        ) as query:
            report = periodic.check("codex", SID, self.rollout, NOW)
        query.assert_called_once_with("codex")
        self.assertEqual(report["native"]["calls"], 55)
        self.assertEqual(report["current"]["responses"], 48)
        with self.assertRaises(ValueError):
            periodic.check("codex", OTHER, self.rollout, NOW)

    def test_worker_and_stale_feedback(self):
        self.write_rollout({"subagent": {}})
        with patch.object(periodic, "native_rows") as query:
            self.tick()
            query.assert_not_called()
        self.write_rollout()
        with patch.object(periodic, "native_rows", return_value=[]):
            self.tick()
        self.assertFalse(periodic.consume(self.state, "codex", SID, NOW + 901))
        self.assertFalse(periodic.consume(self.state, "codex", "../invalid", NOW))

    def test_claude_and_codex_use_their_own_native_rows(self):
        claude = self.home / ".claude/projects/another-checkout" / f"{SID}.jsonl"
        claude.parent.mkdir(parents=True)
        row = {
            "type": "assistant",
            "timestamp": datetime.fromtimestamp(NOW - 10, timezone.utc).isoformat(),
            "message": {
                "id": "msg_test",
                "usage": {"input_tokens": 12, "output_tokens": 3},
            },
        }
        claude.write_text(json.dumps(row) + "\n")
        both = [("claude", SID, NOW - 901), ("codex", SID, NOW - 901)]
        rows = [
            {"sessionId": SID, "provider": "claude", "calls": 4},
            {"sessionId": SID, "provider": "codex", "calls": 55},
        ]
        with patch.object(periodic, "native_rows", return_value=rows) as query:
            periodic.collect(both, self.state, NOW, self.home)
        self.assertEqual(query.call_count, 2)
        c = periodic.last_report(self.state, "claude", SID)
        self.assertEqual((c["native"]["calls"], c["current"]["responses"]), (4, 1))
        self.assertEqual(
            periodic.last_report(self.state, "codex", SID)["native"]["calls"], 55
        )

    def test_manual_check_reuses_automatic_receipt_and_accepts_a_decision(self):
        rows = [{"provider": "codex", "sessionId": SID, "calls": 55}]
        with patch.object(periodic, "native_rows", return_value=rows) as query:
            self.tick()
            r = periodic.check("codex", SID, self.rollout, NOW + 15, self.state)
            periodic.record_action(self.state, "codex", SID, "batch")
            self.assertEqual(
                periodic.prior_action(self.state, "codex", SID, r), "batch"
            )
            query.assert_called_once()

    def test_only_recent_main_activity_in_report_mode(self):
        path = self.home / "watchdog.sqlite3"
        with sqlite3.connect(path) as db:
            db.executescript(
                "CREATE TABLE settings(key,value); CREATE TABLE session(id,harness,first_seen,last_seen); CREATE TABLE event(session,worker,ts);"
            )
            db.execute("INSERT INTO settings VALUES ('mode','report')")
            for sid, worker, ts in [
                (SID, 0, NOW),
                (OTHER, 1, NOW),
                ("idle", 0, NOW - 900),
            ]:
                db.execute(
                    "INSERT INTO session VALUES (?,?,?,?)",
                    (sid, "codex", NOW - 1200, ts),
                )
                db.execute("INSERT INTO event VALUES (?,?,?)", (sid, worker, ts))
        self.assertEqual(
            periodic.active_sessions(path, NOW), [("codex", SID, NOW - 1200)]
        )
        with sqlite3.connect(path) as db:
            db.execute("UPDATE settings SET value='off'")
        self.assertEqual(periodic.active_sessions(path, NOW), [])


if __name__ == "__main__":
    unittest.main()
