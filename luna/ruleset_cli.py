from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence

DEFAULT_RULESET_CACHE_DIR = Path.home() / ".cache" / "luna" / "rulesets"


CommandRunner = Callable[[Sequence[str], Optional[Path]], None]


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="luna ruleset",
        description="Manage Luna rulesets.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    sync = subparsers.add_parser("sync", help="Sync git-backed rulesets into the local cache.")
    sync.add_argument("--repo-path", default=".", help="Repository containing .luna.rulesets.yaml.")
    sync.add_argument("--ruleset-registry", default="", help="Path to .luna.rulesets.yaml.")
    sync.add_argument("--cache-dir", default="", help="Ruleset cache dir. Defaults to ~/.cache/luna/rulesets.")
    sync.add_argument("rulesets", nargs="*", help="Optional ruleset names to sync. Defaults to all git rulesets.")
    return parser.parse_args(list(argv) if argv is not None else None)


def _run(cmd: Sequence[str], cwd: Path | None = None) -> None:
    proc = subprocess.run(
        list(cmd),
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "command failed: "
            + " ".join(cmd)
            + "\nstdout:\n"
            + (proc.stdout or "").strip()
            + "\nstderr:\n"
            + (proc.stderr or "").strip()
        )


def sync_rulesets(
    repo_path: Path,
    registry_path: str = "",
    cache_dir: Path = DEFAULT_RULESET_CACHE_DIR,
    names: Sequence[str] = (),
    runner: CommandRunner = _run,
) -> List[str]:
    from scripts.rule_context import load_ruleset_registry

    registry = load_ruleset_registry(repo_path, registry_path)
    selected = set(names or [])
    synced: List[str] = []
    cache_dir = Path(cache_dir).expanduser().resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)

    for name, definition in sorted(registry.rulesets.items()):
        if selected and name not in selected:
            continue
        if definition.source != "git":
            synced.append(f"skip local ruleset: {name}")
            continue
        _sync_git_ruleset(name, definition, cache_dir, runner)
        synced.append(f"synced git ruleset: {name} -> {cache_dir / name}")

    if selected:
        missing = sorted(selected.difference(registry.rulesets))
        for name in missing:
            synced.append(f"missing ruleset: {name}")
    return synced


def _sync_git_ruleset(
    name: str,
    definition,
    cache_dir: Path,
    runner: CommandRunner,
) -> None:
    if not definition.repo:
        raise ValueError(f"git ruleset {name} is missing repo")
    destination = cache_dir / name
    ref = definition.ref or "main"
    if (destination / ".git").is_dir():
        runner(["git", "fetch", "--all", "--tags", "--prune"], destination)
        runner(["git", "checkout", ref], destination)
        try:
            runner(["git", "pull", "--ff-only"], destination)
        except RuntimeError:
            # Detached SHAs or tags may not have an upstream branch. Fetch + checkout
            # above is enough for those refs.
            pass
        return

    runner(["git", "clone", definition.repo, str(destination)], None)
    runner(["git", "checkout", ref], destination)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command == "sync":
        repo_path = Path(args.repo_path).expanduser().resolve()
        cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else DEFAULT_RULESET_CACHE_DIR
        for line in sync_rulesets(
            repo_path,
            registry_path=args.ruleset_registry,
            cache_dir=cache_dir,
            names=args.rulesets,
        ):
            print(line)
        return 0
    raise SystemExit(f"unknown ruleset command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
