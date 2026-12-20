#!/usr/bin/env python3
"""Prepare distinct central state for Serena's $projectDir template. Never rewrite settings."""

import argparse
import os
import shutil
from collections import Counter
from pathlib import Path


def prepare(state, roots, apply=False):
    """Retain unique state directories and split old basename collisions without copying caches."""
    roots = list(dict.fromkeys(Path(root).resolve() for root in roots))
    counts = Counter(root.name for root in roots)
    targets = []
    for root in roots:
        old = state / "projects" / root.name
        new = state / "checkouts" / root.relative_to("/") / ".serena"
        if new.exists() or new.is_symlink():
            if not (new / "project.yml").is_file():
                raise ValueError(f"incomplete destination for {root}")
            if new.is_symlink() and (counts[root.name] > 1 or new.resolve() != old.resolve()):
                raise ValueError(f"conflicting state link for {root}")
        elif not (old / "project.yml").is_file():
            if (root / ".serena/project.yml").is_file():
                new = root / ".serena"  # Preserve Serena's in-tree fallback.
            else:
                raise ValueError(f"missing project configuration for {root}")
        elif apply:
            new.parent.mkdir(parents=True, exist_ok=True)
            if counts[root.name] == 1:
                new.symlink_to(old, target_is_directory=True)
            else:
                new.mkdir(mode=0o700)
                for filename in ("project.yml", "project.local.yml"):
                    source = old / filename
                    if source.is_file():
                        shutil.copy2(source, new / filename)
        targets.append(new)
    if len({path.resolve() for path in targets}) != len(roots):
        raise ValueError("two roots resolve to the same state directory")
    return targets


def main():
    import yaml
    from filelock import FileLock

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="prepare directories after validation")
    args = parser.parse_args()
    state = Path(os.environ.get("SERENA_HOME", Path.home() / ".serena")).expanduser().resolve()
    config = state / "serena_config.yml"
    if not config.is_file():
        parser.error("Serena configuration not found")
    with FileLock(str(config) + ".lock"):
        data = yaml.safe_load(config.read_text())
        if data.get("project_serena_folder_location") != str(state / "projects/$projectFolderName"):
            parser.error("only the central projects/$projectFolderName layout requires this migration")
        roots = data.get("projects") or []
        if not all(isinstance(root, str) and Path(root).is_absolute() for root in roots):
            parser.error("expected absolute project directories")
        targets = prepare(state, roots)
        if args.apply:
            prepare(state, roots, apply=True)
    print(f"{len(targets)} checkout directories {'prepared' if args.apply else 'validated'}.")
    print(f'Configuration unchanged. Target template: "{state}/checkouts/$projectDir/.serena"')


if __name__ == "__main__":
    main()
