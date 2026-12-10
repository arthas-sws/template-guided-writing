#!/usr/bin/env python3
"""Copy this complete skill to a local Codex skill directory.

Uses only the Python standard library. Existing destinations are never replaced.
The repository is the source; project drafts and materials are not installed.
"""

import argparse
from pathlib import Path
import shutil
import sys


SKILL_NAME = "template-guided-writing"
ENTRIES = ("SKILL.md", "LICENSE", "agents", "assets", "references", "scripts")
SKIP_NAMES = {".git", "__pycache__", ".DS_Store"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


def collect_files(source):
    """Validate and collect files before making any destination directory."""
    collected = []
    for entry in ENTRIES:
        path = source / entry
        if not path.exists():
            raise ValueError("Incomplete package: missing %s" % entry)
        paths = [path] if path.is_file() else sorted(path.rglob("*"))
        if path.is_symlink():
            raise ValueError("Package entries must not be symlinks: %s" % entry)
        for item in paths:
            relative = item.relative_to(source)
            if any(part in SKIP_NAMES for part in relative.parts):
                continue
            if item.suffix in SKIP_SUFFIXES:
                continue
            if item.is_symlink():
                raise ValueError("Package contains a symlink: %s" % relative)
            if item.is_file():
                collected.append((item, relative))
            elif not item.is_dir():
                raise ValueError("Package contains a non-regular file: %s" % relative)
    return collected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dest",
        type=Path,
        default=Path.home() / ".agents" / "skills" / SKILL_NAME,
        help="Full target skill directory; default: ~/.agents/skills/template-guided-writing",
    )
    args = parser.parse_args(argv)
    source = Path(__file__).resolve().parent.parent
    requested = args.dest.expanduser().absolute()
    destination = requested.resolve()

    try:
        if requested.exists() or requested.is_symlink():
            raise ValueError(
                "Destination already exists; nothing changed: %s. "
                "Move the old installation to a backup outside the skills directory first."
                % requested
            )
        if destination == source or source in destination.parents:
            raise ValueError("Choose an installation directory outside the source repository.")
        files = collect_files(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation also protects a destination created after preflight.
        destination.mkdir(exist_ok=False)
    except (OSError, ValueError) as exc:
        print("Installation refused: %s" % exc, file=sys.stderr)
        return 2

    try:
        for item, relative in files:
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
    except OSError as exc:
        print(
            "Installation incomplete at %s: %s. "
            "The source repository and previous installations were not changed."
            % (destination, exc),
            file=sys.stderr,
        )
        return 1

    print("Installed %d files to %s" % (len(files), destination))
    print("Skill entry: %s" % (destination / "SKILL.md"))
    print("In Codex, use /skills or mention $template-guided-writing.")
    print("If the skill does not appear, restart Codex in this environment.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
