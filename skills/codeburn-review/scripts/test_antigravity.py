import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import periodic

SID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000001"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-000000000002"
NOW = 1800000000
PAYLOAD = {
    "hookEventName": "PreInvocation",
    "conversationId": SID,
    "invocationNum": 3,
    "lastUserInput": "private prompt",
}


def row(calls, tokens):
    return {
        "provider": "antigravity",
        "sessionId": SID,
        "calls": calls,
        "inputTokens": tokens,
        "outputTokens": tokens // 2,
        "cacheReadTokens": 0,
        "cacheWriteTokens": 0,
    }


class AntigravityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "codeburn-review"

    def test_recent_large_task_output_is_scoped_and_uses_metadata_only(self):
        logs = self.root / ".gemini/antigravity-cli/brain" / SID / ".system_generated/tasks"
        logs.mkdir(parents=True)
        for name, mib, age in (("task-1.log", 20, 901), ("task-2.log", 3, 45),
                               ("private.log", 100, 5), ("task-3.log", 10, -1)):
            p = logs / name
            with p.open("wb") as stream:
                stream.truncate(mib << 20)
            os.utime(p, (NOW - age, NOW - age))
        (logs / "task-4.log").symlink_to(logs / "private.log")
        with patch.object(Path, "home", return_value=self.root), patch(
            "builtins.open", side_effect=AssertionError("read private content")
        ), patch.object(Path, "open", side_effect=AssertionError("read private content")):
            def review(sid, now):
                return periodic.make_report("antigravity", sid, None, row(7, 20), now, None, None)
            got = review(SID, NOW)
            self.assertEqual(got["largest_task_log_bytes"], 3 << 20)
            self.assertIn("3.0 MiB", got["message"])
            self.assertIn("grep -l", got["suggestion"])
            self.assertNotIn("task-2.log", json.dumps(got))
            self.assertNotIn("grep -l", review(OTHER, NOW)["suggestion"])
            self.assertNotIn("grep -l", review(SID, NOW + 1800)["suggestion"])

    def test_hook_activity_collection_delivery_action_followup(self):
        import agy_review

        self.assertEqual(agy_review.boundary(PAYLOAD, self.state, NOW), {})
        self.assertEqual(agy_review.boundary(PAYLOAD, self.state, NOW + 899), {})
        active = agy_review.active_sessions(self.state, NOW + 900)
        self.assertEqual(active, [("antigravity", SID, NOW)])
        with patch.object(
            periodic,
            "native_rows",
            return_value=[row(8, 125), dict(row(999, 999), sessionId=OTHER)],
        ) as scan:
            periodic.collect(active, self.state, NOW + 899)
            scan.assert_not_called()
            periodic.collect(active, self.state, NOW + 900)
            scan.assert_called_once_with("antigravity")
        received = agy_review.boundary(PAYLOAD, self.state, NOW + 901)
        self.assertIn(
            "8 calls", received["injectSteps"][0]["systemMessage"]["systemMessage"]
        )
        self.assertEqual(agy_review.boundary(PAYLOAD, self.state, NOW + 902), {})
        periodic.record_action(self.state, "antigravity", SID, "batch")
        with patch.object(periodic, "native_rows", return_value=[row(13, 205)]):
            periodic.collect(active, self.state, NOW + 1800)
        second = periodic.last_report(self.state, "antigravity", SID)
        self.assertEqual(second["prior_action"], "batch")
        self.assertEqual(second["current"]["responses"], 5)
        self.assertEqual(second["current"]["new_input"], 80)
        self.assertIn("80", second["message"])
        self.assertNotIn("private prompt", json.dumps(second))

    def test_quiet_invalid_child_idle_and_disable(self):
        import agy_review

        for wrong in [
            None,
            [],
            dict(PAYLOAD, conversationId="../invalid"),
            dict(PAYLOAD, parentConversationId=OTHER),
            dict(PAYLOAD, hookEventName="PostInvocation"),
        ]:
            self.assertEqual(agy_review.boundary(wrong, self.state, NOW), {})
        self.assertFalse(self.state.exists())
        with patch.dict(os.environ, {"CODEBURN_REVIEW_DISABLED": "1"}):
            self.assertEqual(agy_review.boundary(PAYLOAD, self.state, NOW), {})
        self.assertFalse(self.state.exists())
        agy_review.boundary(PAYLOAD, self.state, NOW)
        self.assertEqual(
            agy_review.active_sessions(self.state, NOW + periodic.RECENT + 1), []
        )

    def test_missing_measurement_rollover_and_reset_are_not_savings(self):
        import agy_review

        day = 1799928000
        for gap, counter in [(86400, 100), (900, 3)]:
            old = {
                "checked": day,
                "native": {k: 55 for k in periodic.NATIVE_FIELDS},
                "current": None,
            }
            report = periodic.make_report(
                "antigravity", SID, None, row(counter, 16), day + gap, old, ""
            )
            self.assertIsNone(report["current"])
            self.assertFalse(report["data_complete"])
        with patch.object(periodic, "native_rows", return_value=[]):
            r = periodic.check("antigravity", SID, None, NOW, self.state)
            self.assertIsNone(r["native"])
            self.assertIn("unmeasured", r["message"])
        self.assertEqual(agy_review.active_sessions(self.state, NOW), [])


if __name__ == "__main__":
    unittest.main()
