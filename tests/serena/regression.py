"""Known callers and adversarial constructs independent of the historical trace."""

import json
import re
import subprocess
import tempfile
from pathlib import Path

from isolation import GUARDED
from mcp_test import Server


def evidence(refs):
    # Compare every returned match, including duplicates, location, kind and enclosing symbol.
    result = []
    for file, kinds in refs.items():
        for kind, rows in kinds.items():
            for row in rows:
                data = dict(row)
                snippet = data.pop("content_around_reference", "")
                lines = [line for line in snippet.splitlines() if re.match(r"^\s*>\s*\d+:", line)]
                result.append((file, kind, data, lines or snippet))
    return sorted(result, key=str)


CPP = """namespace alpha {
struct Box {
  explicit Box(int size): count(size) {}
  int count;
};
int score(int value) { return value+11; }
double score(double value) { return value+0.25; }
template<class T> T twice(T x) { return x+x; }
int direct_int() { return score(3); }
double direct_double() { return score(3.5); }
int template_caller() { return twice(12); }
int construct() { Box b(1); return b.count; }
}
namespace beta {
struct Box { int value; };
int other() { Box b{2}; return b.value; }
}
namespace alpha {
int repeated() { return 44; }
int repeated_user() { return repeated(); }
}
inline int callback(int x) { return x-9; }
int local_user() { return callback(4); }
inline int quiet(int x) { return x+3; }
"""
LINK = """#include "unit.hpp"
#define REGISTER(key, fn) auto key = &fn
REGISTER(handler, callback);
using Alias = alpha::Box;
int through_alias() { Alias b(7); return b.count; }
int remote() { return quiet(2) + callback(1); }
"""
GENERATED = """int dispatch() { return handler(9); }"""
EXPECTED = {
    "alpha/Box": ("explicit Box", "construct"),
    "beta/Box": ("int value", "other"),
    "alpha/score/int": ("int score(int", "direct_int"),
    "alpha/score/double": ("double score(double", "direct_double"),
    "alpha/twice": ("twice(T", "template_caller"),
    "alpha/repeated": ("return 44", "repeated_user"),
    "callback": ("return x-9", "local_user"),
    "quiet": ("return x+3", None),
}


def verify(base):
    root = base / "templates"
    root.mkdir()
    path = root / "unit.hpp"
    path.write_text(CPP)
    (root / "registry.cpp").write_text(LINK)
    (root / "dispatch.generated.inc").write_text(GENERATED)
    kw = dict(checkout=str(root), relative_path="unit.hpp")
    with Server(base / "nav", root, GUARDED) as s:
        err, activation = s.activate(root)
        assert not err and str(root) in activation

        def query(tool, **kwargs):
            err, r = s.call(tool, **kw, **kwargs)
            assert not err, r[:160]
            return json.loads(r)

        def meta(name):
            return query("find_symbol", name_path_pattern=name)

        def body(name):
            rows = query("find_symbol", name_path_pattern=name, include_body=True)
            assert len(rows) == 1
            return rows[0]["body"]

        overview = query("get_symbols_overview", depth=0)
        assert "Namespace" in overview and "alpha" in str(overview)
        assert not meta("unknown_symbol")
        resolved = {}
        for short in ["score", "Box", "twice", "repeated", "callback", "quiet"]:
            rows = meta(short)
            assert rows and all("body" not in r for r in rows)
            if short == "score":
                assert len(rows) == 2
            if short == "Box":
                assert {r["kind"] for r in rows} == {"Class", "Constructor"}
            for row in rows:
                if row["kind"] == "Constructor":
                    continue
                full = row["name_path"]
                target = "/" + full
                definition = body(target)
                kind = "int" if "int score(int" in definition else "double"
                key = full.split("/")[0].split("[")[0] + "/" + short if "/" in full else short
                if short == "score":
                    assert "[" in full.split("/")[-1]
                    key += "/" + kind
                marker, caller = EXPECTED[key]
                assert marker in definition and key not in resolved, key
                refs = query("find_referencing_symbols", name_path=target, compact=True)
                if caller:
                    assert caller in str(refs), (key, str(refs)[:300])
                else:
                    assert refs == {}
                if key == "callback":
                    assert "remote" not in str(refs)
                    expanded = query("find_referencing_symbols", name_path=target)
                    assert evidence(expanded) == evidence(refs)
                    err, short_result = s.call(
                        "find_referencing_symbols", **kw, name_path=target, max_answer_chars=10, compact=True
                    )
                    assert not err and "too long" in short_result.lower(), short_result[:180]
                resolved[key] = target
        assert set(resolved) == set(EXPECTED)

        # Clangd with background indexing off missed a cross-file caller even with nonempty results.
        def scan(pattern):
            return subprocess.run(
                ["rg", "-n", "-m", "8", "-g", "*.cpp", "-g", "*.inc", "--", pattern, "."],
                cwd=root,
                capture_output=True,
                text=True,
                check=True,
            ).stdout

        first = scan(r"\b(quiet|callback|Box)\b")
        assert "remote()" in first and "REGISTER(handler, callback)" in first and "using Alias" in first
        second = scan(r"\b(Alias|handler)\b")
        assert "dispatch()" in second and "through_alias()" in second
        # Editing the same file reverses indices. Rediscover and revalidate signatures.
        old = resolved["alpha/score/int"]
        lines = CPP.splitlines()
        lines[5], lines[6] = lines[6], lines[5]
        path.write_text("\n".join(lines) + "\n")
        changed = meta("score")
        new = next("/" + r["name_path"] for r in changed if "int score(int" in body("/" + r["name_path"]))
        assert new != old and "direct_int" in str(query("find_referencing_symbols", name_path=new))
    return dict(
        definitions=len(resolved),
        direct_callers=7,
        empty=1,
        partial=1,
        expanded=1,
        lexical_callers=3,
        overload_refresh=1,
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        print(json.dumps(verify(Path(d).resolve())))
