"""Regression for a session change between activation and use, including equal directory names."""

import concurrent.futures as futures
import json
import subprocess
import tempfile
import threading
from pathlib import Path

from mcp_test import ROOT, SERENA, Server, private_config

GUARDED = ROOT / "scripts/serena_mcp.py"
LOOKUP = dict(relative_path="unit.cpp", name_path_pattern="/math/score", include_body=True)


def worktrees(base):
    a, b = base / "left/demo", base / "right/demo"
    a.mkdir(parents=True)

    def git(*args):
        subprocess.run(["git", "-C", str(a), *args], check=True, capture_output=True)

    git("init", "-q")
    (a / "unit.cpp").write_text(
        "namespace math { int score() { return 71; } int left_use() { return score(); } }\n"
    )
    git("add", "unit.cpp")
    git(
        "-c",
        "user.email=fixture@localhost",
        "-c",
        "user.name=fixture",
        "commit",
        "-qm",
        "test: local isolated worktree",
    )
    git("worktree", "add", "--detach", "-q", str(b))
    (b / "unit.cpp").write_text(
        (a / "unit.cpp").read_text().replace("71", "92").replace("left_use", "right_use")
    )
    return a, b


def run(base, command=GUARDED):
    a, b = worktrees(base)
    stats = dict(checked=0, rejected=0, incorrect=0, baseline_wrong=0)

    def require_reject(reply):
        err, result = reply
        assert err and any(k in result.lower() for k in ("checkout", "switch_from", "relative_path")), result[
            :250
        ]
        stats["rejected"] += 1

    with Server(base / "legacy", a, SERENA) as s:
        assert not s.activate(a)[0]
        assert "71" in s.call("find_symbol", **LOOKUP)[1]
        assert not s.activate(b)[0]
        err, body = s.call("find_symbol", **LOOKUP)
        assert not err and "return 92;" in body, body[:300]
        stats["baseline_wrong"] += 1
    print("Reproduced silent cross-worktree result on stock Serena.", flush=True)
    with Server(base / "shared", a, command) as s:
        assert not s.activate(a)[0]
        require_reject(s.activate(b))
        require_reject(s.call("find_symbol", **LOOKUP))
        require_reject(s.call("find_symbol", **LOOKUP, checkout=str(b)))
        for name, schema in s.schemas.items():
            if name not in ("activate_project", "get_current_config", "initial_instructions"):
                assert "checkout" in schema["inputSchema"]["required"], name
        assert not s.call("activate_project", project=str(b), session=s.session, switch_from=str(a))[0]
        require_reject(s.call("find_symbol", **LOOKUP, checkout=str(a)))
        require_reject(
            s.call(
                "find_referencing_symbols", name_path="/math/score", relative_path="unit.cpp", checkout=str(a)
            )
        )
        assert "return 92;" in s.call("find_symbol", **LOOKUP, checkout=str(b))[1]
        # Competing activations from another session overlap valid and stale reads.
        import re

        second = re.search(r"session id is `([^`]+)", s.call("initial_instructions")[1])[1]
        assert second != s.session
        calls = [
            ("activate_project", dict(project=str(a), session=second)),
            ("find_symbol", dict(**LOOKUP, checkout=str(b))),
            ("find_symbol", dict(**LOOKUP, checkout=str(a))),
            (
                "find_referencing_symbols",
                dict(relative_path="unit.cpp", name_path="/math/score", checkout=str(b)),
            ),
        ]
        stats["shared_correct"] = 0
        for _ in range(3):
            switched, body, stale, refs = s.overlap(calls)
            require_reject(switched)
            require_reject(stale)
            assert not body[0] and "return 92;" in body[1] and "return 71;" not in body[1]
            assert not refs[0] and "right_use" in refs[1] and "left_use" not in refs[1]
            stats["shared_correct"] += 2
        (b / "escape.cpp").symlink_to(a / "unit.cpp")
        require_reject(s.call("get_symbols_overview", relative_path="escape.cpp", checkout=str(b)))
        require_reject(s.call("get_symbols_overview", relative_path=str(a / "unit.cpp"), checkout=str(b)))
        require_reject(s.call("get_symbols_overview", relative_path="../demo/unit.cpp", checkout=str(b)))
        require_reject(s.call("activate_project", project=str(a), session=s.session, switch_from=str(a)))
        assert "return 92;" in s.call("find_symbol", **LOOKUP, checkout=str(b))[1]
        # A deleted/recreated worktree can have exactly the same absolute name.
        moved = base / "displaced"
        b.rename(moved)
        b.mkdir()
        (b / "unit.cpp").write_text("namespace math { int score() {return 901;} }")
        try:
            require_reject(s.call("find_symbol", **LOOKUP, checkout=str(b)))
        finally:
            (b / "unit.cpp").unlink()
            b.rmdir()
            moved.rename(b)
    shared = base / "concurrent"
    private_config(shared, True)
    barrier = threading.Barrier(2)

    def worker(p, marker, other):
        with Server(shared, p, command) as s:
            assert not s.activate(p)[0]
            barrier.wait(timeout=30)
            results = []
            for _ in range(4):
                err, body = s.call("find_symbol", **LOOKUP, checkout=str(p))
                assert not err, body[:220]
                results.append(
                    marker + "_use" not in body
                    and ("return 71;" if marker == "left" else "return 92;") in body
                )
                err, refs = s.call(
                    "find_referencing_symbols",
                    name_path="/math/score",
                    relative_path="unit.cpp",
                    checkout=str(p),
                )
                assert not err, refs[:220]
                results.append(marker + "_use" in refs and other + "_use" not in refs)
            return results

    with futures.ThreadPoolExecutor(2) as pool:
        tasks = [pool.submit(worker, a, "left", "right"), pool.submit(worker, b, "right", "left")]
        outcomes = [v for task in tasks for v in task.result()]
    state = [shared / "checkouts" / root.relative_to("/") / ".serena" for root in (a, b)]
    assert all((d / "project.yml").is_file() for d in state) and not state[0].samefile(state[1])
    import yaml

    assert set(yaml.safe_load((shared / "serena_config.yml").read_text())["projects"]) == {str(a), str(b)}
    stats.update(checked=len(outcomes), incorrect=outcomes.count(False))
    assert stats["incorrect"] == 0, stats
    return stats


if __name__ == "__main__":
    import sys

    with tempfile.TemporaryDirectory() as d:
        print(json.dumps(run(Path(d).resolve(), SERENA if "--stock" in sys.argv else GUARDED)))
