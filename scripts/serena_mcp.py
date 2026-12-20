#!/usr/bin/env python3
"""Checkout-aware Serena stdio entry point. All execution stays in Serena's task queue."""

import inspect
import json
import re
from functools import wraps
from pathlib import Path


def canonical(value):
    path = Path(value)
    if not path.is_absolute() or not path.is_dir() or str(path.resolve()) != value:
        raise ValueError("checkout must be an existing canonical absolute directory")
    return path


def check_identity(project):
    root = Path(project.project_root)
    current = root.stat()
    identity = (current.st_dev, current.st_ino)
    if getattr(project, "_navigation_root", identity) != identity:
        raise ValueError("checkout directory replaced. Reconnect this server.")
    project._navigation_root = identity


def check_relative(root, value):
    if value:
        part = Path(value)
        if part.is_absolute() or ".." in part.parts or not (root / part).resolve().is_relative_to(root):
            raise ValueError("relative_path escapes checkout")


def compact_hits(text):
    """Keep each match, kind, enclosing symbol and range. Pass notices through intact."""
    if not text.startswith("{"):
        return text
    groups = json.loads(text)
    for kinds in groups.values():
        for rows in kinds.values():
            for row in rows:
                snippet = row.get("content_around_reference", "")
                hits = [line for line in snippet.splitlines() if re.match(r"^\s*>\s*\d+:", line)]
                if hits:
                    row["content_around_reference"] = "\n".join(hits)
    return json.dumps(groups, ensure_ascii=False, separators=(",", ":"))


def guard(cls):
    name = cls.get_name_from_cls()
    if name == "get_current_config":
        return
    initial = name == "initial_instructions"
    activate = name == "activate_project"
    refs = name == "find_referencing_symbols"
    apply = cls.apply

    @wraps(apply)
    def checked(self, *args, **kw):
        if initial:
            active = self.agent.get_active_project()
            if active:
                check_identity(active)
            return apply(self, *args, **kw)
        if activate:
            root = canonical(kw["project"])
            previous = kw.pop("switch_from", "")
            active = self.agent.get_active_project()
            old = active.project_root if active else ""
            if previous != old and (previous or (old and old != str(root))):
                raise ValueError(
                    "checkout already active. Use a separate server or explicitly confirm switch_from."
                )
            result = apply(self, *args, **kw)
            if self.get_project_root() != str(root):
                raise ValueError("checkout activation mismatch")
            check_identity(self.project)
            return result

        root = canonical(kw.pop("checkout"))
        if self.get_project_root() != str(root):
            raise ValueError("checkout mismatch. Stop and use the intended server.")
        check_identity(self.project)
        check_relative(root, kw.get("relative_path"))
        compact = refs and kw.pop("compact", False)
        result = apply(self, *args, **kw)
        check_identity(self.project)
        return compact_hits(result) if compact else result

    # Serena derives both MCP validation and its schema from the apply signature.
    sig = inspect.signature(apply)
    params = list(sig.parameters.values())
    P = inspect.Parameter
    if activate:
        params.append(P("switch_from", P.KEYWORD_ONLY, annotation=str, default=""))
    elif not initial:
        params.append(P("checkout", P.KEYWORD_ONLY, annotation=str))
    if refs:
        params.append(P("compact", P.KEYWORD_ONLY, annotation=bool, default=False))
    checked.__signature__ = sig.replace(parameters=params)
    cls.apply = checked


if __name__ == "__main__":
    from serena.cli import top_level
    from serena.tools.tools_base import ToolRegistry

    for tool in ToolRegistry().get_all_tool_classes():
        guard(tool)
    top_level()
