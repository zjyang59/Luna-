from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Iterable, List


HELP = """usage: luna <command> [args]

Commands:
  prepare   Run repository pre-analysis and write .code-review artifacts.
  publish-gitlab
            Post a Markdown report as a GitLab merge request note.
  review    Run serial AI review over prepared review groups.
  ruleset   Manage rulesets, including git-backed ruleset sync.
  write     Write final review markdown into .code-review/review_result/.

Use `luna <command> --help` to see command-specific options.

Compatibility: `vibe-review` remains available as a deprecated alias.
"""


def _legacy_scripts_dir() -> Path:
    source_tree_scripts = Path(__file__).resolve().parents[1] / "scripts"
    if source_tree_scripts.is_dir():
        return source_tree_scripts

    scripts_pkg = importlib.import_module("scripts")
    scripts_file = getattr(scripts_pkg, "__file__", "")
    if not scripts_file:
        raise RuntimeError("cannot locate packaged legacy scripts")
    return Path(scripts_file).resolve().parent


def _run_legacy_main(module_name: str, forwarded_args: List[str], command_name: str) -> int:
    scripts_dir = _legacy_scripts_dir()
    scripts_dir_text = str(scripts_dir)
    if scripts_dir_text not in sys.path:
        sys.path.insert(0, scripts_dir_text)

    module = importlib.import_module(module_name)
    old_argv = sys.argv
    sys.argv = [f"luna {command_name}", *forwarded_args]
    try:
        module.main()
    finally:
        sys.argv = old_argv
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help"}:
        print(HELP, end="")
        return 0

    command, forwarded_args = args[0], args[1:]
    if command == "prepare":
        return _run_legacy_main("review_commit", forwarded_args, command)
    if command == "publish-gitlab":
        from luna.gitlab_publish import main as publish_gitlab_main

        return publish_gitlab_main(forwarded_args)
    if command == "review":
        from luna.review_agent import main as review_main

        return review_main(forwarded_args)
    if command == "ruleset":
        from luna.ruleset_cli import main as ruleset_main

        return ruleset_main(forwarded_args)
    if command == "write":
        return _run_legacy_main("write_review_result", forwarded_args, command)

    print(f"unknown command: {command}\n", file=sys.stderr, end="")
    print(HELP, file=sys.stderr, end="")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
