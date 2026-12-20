"""Exercise the same guarded apply functions used by Serena, without an LSP dependency."""

import inspect
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from scripts.serena_mcp import compact_hits, guard


class GuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.a, self.b = [root / parent / "demo" for parent in ("one", "two")]
        for path in (self.a, self.b):
            path.mkdir(parents=True)
        self.project = SimpleNamespace(project_root=str(self.a))
        self.calls = []

    def tool(self, name):
        class Tool:
            @classmethod
            def get_name_from_cls(cls):
                return name

            def get_project_root(self):
                return self.project.project_root

            def apply(self, relative_path=None, project=None):
                self.calls.append((relative_path, project))
                if project:
                    self.project = SimpleNamespace(project_root=project)
                return "ok"

        guard(Tool)
        tool = Tool()
        tool.project, tool.calls = self.project, self.calls
        tool.agent = SimpleNamespace(get_active_project=lambda: tool.project)
        return tool

    def test_stale_lookup_and_edit_fail_before_dispatch(self):
        for name in ("find_symbol", "find_referencing_symbols", "replace_symbol_body"):
            tool = self.tool(name)
            param = inspect.signature(tool.apply).parameters["checkout"]
            self.assertIs(param.default, inspect.Parameter.empty)
            with self.assertRaisesRegex(ValueError, "mismatch"):
                tool.apply(checkout=str(self.b), relative_path="unit.py")
        self.assertEqual(self.calls, [])

    def test_switch_requires_current_root(self):
        tool = self.tool("activate_project")
        for stale in ("", str(self.b)):
            with self.assertRaisesRegex(ValueError, "switch_from"):
                tool.apply(project=str(self.b), switch_from=stale)
        self.assertEqual(self.calls, [])
        tool.apply(project=str(self.b), switch_from=str(self.a))
        self.assertEqual(tool.get_project_root(), str(self.b))

    def test_replaced_directory_and_path_escapes(self):
        tool = self.tool("find_symbol")
        (self.a / "outside").symlink_to(self.b)
        for rel in ("../demo/unit.py", str(self.b), "outside/unit.py"):
            with self.assertRaisesRegex(ValueError, "relative_path"):
                tool.apply(checkout=str(self.a), relative_path=rel)
        self.assertEqual(tool.apply(checkout=str(self.a), relative_path="unit.py"), "ok")
        self.a.rename(self.a.with_name("old"))
        self.a.mkdir()
        with self.assertRaisesRegex(ValueError, "replaced"):
            tool.apply(checkout=str(self.a), relative_path="unit.py")
        self.assertEqual(len(self.calls), 1)

    def test_compact_keeps_matches_unrecognized_context_and_truncation(self):
        rows = [
            {"name_path": "Foo/use", "content_around_reference": "  1: header\n >  2: hit\n >  3: hit"},
            {"name_path": "bar", "content_around_reference": "alternate format"},
        ]
        hits = json.loads(compact_hits(json.dumps({"a.py": {"Method": rows}})))
        self.assertEqual(hits["a.py"]["Method"][0]["content_around_reference"], " >  2: hit\n >  3: hit")
        self.assertEqual(hits["a.py"]["Method"][1], rows[1])
        for notice in ("{}", "Result too long", "[]"):
            self.assertEqual(compact_hits(notice), notice)


class StateTests(unittest.TestCase):
    def test_preview_then_separate_collisions_and_preserve_unique_settings(self):
        from scripts.serena_state import prepare

        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            state = base / "state"
            roots = [base / folder for folder in ("a/demo", "b/demo", "library")]
            for root in roots:
                root.mkdir(parents=True)
                folder = state / "projects" / root.name
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "project.yml").write_text("read_only: true\n")
                (folder / "project.local.yml").write_text("local: true\n")
                (folder / "cache").touch()
            targets = prepare(state, roots)
            self.assertFalse((state / "checkouts").exists())
            self.assertEqual(prepare(state, roots, apply=True), targets)
            self.assertEqual(prepare(state, roots, apply=True), targets)
            self.assertEqual(len({t.resolve() for t in targets}), 3)
            for target in targets:
                self.assertEqual((target / "project.local.yml").read_text(), "local: true\n")
            self.assertEqual([(t / "cache").exists() for t in targets], [False, False, True])
            self.assertTrue((state / "projects/demo/cache").exists())
