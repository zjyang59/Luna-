import argparse
import getpass
import os
import platform
import re
from pathlib import Path
from typing import Dict, List, Sequence, Set, Tuple

from config import (
    create_default_review_config,
    resolve_rule_selection,
)
from diff_blocks import (
    build_review_blocks,
    get_commit_metadata,
    load_diff_files,
    materialize_commit_snapshot,
    resolve_base_commit,
    validate_repo_and_commit,
)
from gitlab_mr import fetch_gitlab_mr_ref
from models import (
    ContextQueryProtocol,
    DiffFile,
    EvidencePack,
    MatchedRule,
    ReviewAnchor,
    ReviewBundle,
    ReviewContext,
    ReviewEntry,
    ReviewPlan,
    ReviewRoleTarget,
)
from reporting import (
    TimingRecorder,
    compute_rule_recall_stats,
    write_bundle_json,
    write_bundle_markdown,
    write_lazy_review_artifacts,
)
from rule_context import (
    load_project_review_config,
    load_ruleset_registry,
    resolve_project_rule_context,
)
from rule_recall import (
    build_rg_snapshot_search_config,
    build_recalled_rules,
    DOCKER_AST_ROOT,
    DOCKER_AST_HOST_ROOT,
    load_ast_grep_rule_catalog_from_roots,
    load_ast_grep_rule_catalog,
    materialize_ast_grep_config_from_rule_dirs,
    scan_ast_grep_hits,
)
from review_groups import build_review_groups, compute_review_group_coverage


def _safe_name(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip())
    return safe.strip("-") or "user"


def default_ast_checker_container() -> str:
    return f"ast-checker-{_safe_name(getpass.getuser())}"


def default_ast_grep_runner() -> str:
    return "docker" if platform.system().lower() == "linux" else "local"


def group_diff_files_by_enabled_rules(
    diff_files: Sequence[DiffFile],
    review_blocks: Sequence,
    allowed_rule_ids_by_block: Dict[str, Set[str]],
) -> List[Tuple[List[str], List[DiffFile]]]:
    file_rule_ids: Dict[str, Set[str]] = {}
    for block in review_blocks:
        allowed = allowed_rule_ids_by_block.get(block.block_id)
        if allowed is None:
            continue
        file_rule_ids.setdefault(block.file_path, set()).update(allowed)

    grouped: Dict[Tuple[str, ...], List[DiffFile]] = {}
    for diff_file in diff_files:
        rule_ids = tuple(sorted(file_rule_ids.get(diff_file.file_path, set())))
        if not rule_ids:
            continue
        grouped.setdefault(rule_ids, []).append(diff_file)
    return [(list(rule_ids), files) for rule_ids, files in sorted(grouped.items())]


def build_runner_info(
    args: argparse.Namespace,
    ast_grep_config: Path,
    ast_grep_rules_root: Path,
    ast_grep_rule_count: int,
    enabled_rule_count: int,
    config_paths: Sequence[str],
    rule_config_paths: Sequence[str] = (),
    rule_source_dirs: Sequence[str] = (),
    rg_snapshot_search: Dict[str, object] = None,
    review_source: Dict[str, object] = None,
) -> Dict[str, object]:
    ordered_config_paths = sorted(set(config_paths), key=lambda item: (item != "<default>", item))
    ordered_rule_config_paths = sorted(set(rule_config_paths), key=lambda item: (item == "<none>", item))
    ordered_rule_source_dirs = sorted(set(rule_source_dirs))
    rg_snapshot_search = rg_snapshot_search or {}
    review_source = review_source or {}
    is_docker_runner = getattr(args, "ast_grep_runner", "") == "docker"
    info = {
        "ast_grep_runner": args.ast_grep_runner,
        "context_search_runner": getattr(args, "context_search_runner", "auto"),
        "ast_checker_container": getattr(args, "ast_checker_container", ""),
        "ast_checker_container_auto": bool(getattr(args, "ast_checker_container_auto", False)),
        "docker_ast_root": str(DOCKER_AST_ROOT) if is_docker_runner else "",
        "docker_ast_host_root": str(DOCKER_AST_HOST_ROOT) if is_docker_runner else "",
        "ast_grep_config": str(ast_grep_config),
        "ast_grep_rules_root": str(ast_grep_rules_root),
        "ast_grep_rule_count": ast_grep_rule_count,
        "enabled_ast_grep_rule_count": enabled_rule_count,
        "top_k_rules": args.top_k_rules or 0,
        "context_backend": "rg_snapshot_search",
        "context_execution": rg_snapshot_search.get("execution", "local"),
        "context_tool": rg_snapshot_search.get("tool", "rg"),
        "context_degraded": bool(rg_snapshot_search.get("degraded", False)),
        "context_snapshot_root": rg_snapshot_search.get("snapshot_root", ""),
        "context_command_template": rg_snapshot_search.get("command_template", ""),
        "review_config_paths": ordered_config_paths,
        "rule_config_paths": ordered_rule_config_paths,
        "rule_source_dirs": ordered_rule_source_dirs,
    }
    if review_source:
        info["review_source"] = review_source
    return info


def build_context_query_protocol(
    configs: Sequence[object],
    rg_snapshot_search: Dict[str, object] = None,
) -> ContextQueryProtocol:
    budgets = [
        int(getattr(config, "graph_query_budget_per_block", 0) or 0)
        for config in configs
    ]
    rounds = [
        int(getattr(config, "evidence_rounds_per_suspicion", 0) or 0)
        for config in configs
    ]
    return ContextQueryProtocol(
        query_budget_per_block=max([8, *budgets]),
        evidence_rounds_per_suspicion=max([2, *rounds]),
        fallback_backends=["grep"] if (rg_snapshot_search or {}).get("degraded") else ["tree_sitter", "grep"],
        backend_options={"rg_snapshot_search": rg_snapshot_search or {}},
    )


def build_role_review_targets(configs: Sequence[object]) -> List[ReviewRoleTarget]:
    by_id: Dict[str, ReviewRoleTarget] = {}
    for config in configs:
        for role_config in getattr(config, "review_roles", []) or []:
            target = ReviewRoleTarget.from_dict(role_config.to_target_dict())
            by_id.setdefault(target.role_id, target)
    return list(by_id.values())


def _unique_paths(paths: Sequence[Path]) -> List[Path]:
    seen = set()
    unique: List[Path] = []
    for path in paths:
        resolved = Path(path).expanduser().resolve()
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        unique.append(resolved)
    return unique


def _load_rule_catalog_for_dirs(rule_dirs: Sequence[Path]):
    return load_ast_grep_rule_catalog_from_roots(_unique_paths(rule_dirs))


def resolve_effective_ast_grep_inputs(
    args: argparse.Namespace,
    repo_path: Path,
    review_blocks: Sequence[object],
    output_dir: Path,
    commit_short: str,
) -> Tuple[Path, Path, Dict[str, object]]:
    if args.ast_grep_config or args.ast_grep_rules_root:
        explicit_rules_root = (
            Path(args.ast_grep_rules_root).expanduser().resolve()
            if args.ast_grep_rules_root
            else Path(args.ast_grep_config).expanduser().resolve().parent / "rules"
        )
        if args.ast_grep_config:
            ast_grep_config = Path(args.ast_grep_config).expanduser().resolve()
            ast_grep_rules_root = explicit_rules_root.resolve()
        else:
            ast_grep_config, ast_grep_rules_root, copied_files = materialize_ast_grep_config_from_rule_dirs(
                [explicit_rules_root],
                output_dir / "effective-rules" / commit_short,
            )
        full_catalog = load_ast_grep_rule_catalog(str(ast_grep_rules_root))
        allowed_rule_ids_by_block = {
            block.block_id: set(full_catalog.keys())
            for block in review_blocks
        }
        return ast_grep_config, ast_grep_rules_root, {
            "full_catalog": full_catalog,
            "enabled_catalog": full_catalog,
            "allowed_rule_ids_by_block": allowed_rule_ids_by_block,
            "block_rule_config_paths": {
                block.block_id: "<explicit-ast-grep-rules>"
                for block in review_blocks
            },
            "block_project_names": {
                block.block_id: "<explicit-ast-grep-rules>"
                for block in review_blocks
            },
            "block_matched_path_patterns": {
                block.block_id: []
                for block in review_blocks
            },
            "block_rulesets": {
                block.block_id: ["<explicit-ast-grep-rules>"]
                for block in review_blocks
            },
            "block_rule_source_dirs": {
                block.block_id: [str(ast_grep_rules_root)]
                for block in review_blocks
            },
            "rule_config_paths": ["<explicit-ast-grep-rules>"],
            "rule_source_dirs": [str(ast_grep_rules_root)],
            "warnings": [],
        }

    project_config = load_project_review_config(
        repo_path,
        getattr(args, "rule_config", ""),
    )
    ruleset_registry = load_ruleset_registry(
        repo_path,
        getattr(args, "ruleset_registry", ""),
    )
    ruleset_cache_dir = Path(
        getattr(args, "ruleset_cache_dir", "") or "~/.cache/luna/rulesets"
    ).expanduser()

    block_contexts = {}
    rule_config_paths = set()
    rule_source_dirs: List[Path] = []
    for block in review_blocks:
        context = resolve_project_rule_context(
            repo_path,
            block.file_path,
            project_config,
            ruleset_registry,
            cache_dir=ruleset_cache_dir,
        )
        block_contexts[block.block_id] = context
        rule_config_paths.add(context.config_path)
        rule_source_dirs.extend(context.rule_source_dirs)

    unique_rule_source_dirs = _unique_paths(rule_source_dirs)
    ast_grep_config, ast_grep_rules_root, copied_files = materialize_ast_grep_config_from_rule_dirs(
        unique_rule_source_dirs,
        output_dir / "effective-rules" / commit_short,
    )
    full_catalog = load_ast_grep_rule_catalog_from_roots(unique_rule_source_dirs)
    allowed_rule_ids_by_block = {}
    for block in review_blocks:
        context = block_contexts.get(block.block_id)
        block_catalog = _load_rule_catalog_for_dirs(context.rule_source_dirs if context else [])
        allowed_rule_ids_by_block[block.block_id] = set(block_catalog.keys())

    warnings = []
    for context in block_contexts.values():
        warnings.extend(context.warnings)
    warnings = list(dict.fromkeys(warnings))
    if not copied_files:
        warnings.append(
            "no ast-grep YAML files found under .luna.yaml-selected rulesets"
        )

    return ast_grep_config, ast_grep_rules_root, {
        "full_catalog": full_catalog,
        "enabled_catalog": full_catalog,
        "allowed_rule_ids_by_block": allowed_rule_ids_by_block,
        "block_rule_config_paths": {
            block_id: context.config_path for block_id, context in block_contexts.items()
        },
        "block_project_names": {
            block_id: context.project_name for block_id, context in block_contexts.items()
        },
        "block_matched_path_patterns": {
            block_id: list(context.matched_path_patterns)
            for block_id, context in block_contexts.items()
        },
        "block_rulesets": {
            block_id: list(context.rulesets)
            for block_id, context in block_contexts.items()
        },
        "block_rule_source_dirs": {
            block_id: [str(path) for path in _unique_paths(context.rule_source_dirs)]
            for block_id, context in block_contexts.items()
        },
        "rule_config_paths": sorted(rule_config_paths),
        "rule_source_dirs": [str(path) for path in unique_rule_source_dirs],
        "warnings": warnings,
    }


def _slice_lines(content: str, start_line: int, end_line: int) -> str:
    raw_lines = content.splitlines()
    if not raw_lines:
        return ""
    start = max(1, start_line)
    end = min(len(raw_lines), end_line)
    return "\n".join(raw_lines[start - 1 : end])


def _build_ast_grep_match_details(
    block,
    diff_file: DiffFile,
    matched_rules: Sequence[MatchedRule],
    ast_grep_hits: Sequence[object],
) -> List[Dict[str, object]]:
    matched_rule_ids = {rule.rule_id for rule in matched_rules}
    if not matched_rule_ids:
        return []

    details: List[Dict[str, object]] = []
    seen = set()
    for hit in ast_grep_hits:
        rule_id = str(getattr(hit, "rule_id", "") or "")
        file_path = str(getattr(hit, "file_path", "") or "")
        if rule_id not in matched_rule_ids or file_path != block.file_path:
            continue
        start_line = int(getattr(hit, "start_line", 0) or 0)
        end_line = int(getattr(hit, "end_line", start_line) or start_line)
        if end_line < block.start_line or start_line > block.end_line:
            continue
        key = (rule_id, file_path, start_line, end_line)
        if key in seen:
            continue
        seen.add(key)
        details.append(
            {
                "rule_id": rule_id,
                "file_path": file_path,
                "start_line": start_line,
                "end_line": end_line,
                "message": str(getattr(hit, "message", "") or ""),
                "severity": str(getattr(hit, "severity", "") or ""),
                "snippet": _slice_lines(diff_file.content, start_line, end_line),
            }
        )
    return details


def build_starter_evidence_pack(
    block,
    diff_file: DiffFile,
    matched_rules: Sequence[MatchedRule],
    ast_grep_hits: Sequence[object],
) -> EvidencePack:
    return EvidencePack(
        block_id=block.block_id,
        core_snippet=block.snippet,
        scope_snippet=block.snippet,
        added_only_snippet=block.added_only_snippet,
        related_definitions=[],
        ast_summary=block.ast_summary,
        matched_rules=list(matched_rules),
        ast_grep_matches=_build_ast_grep_match_details(
            block,
            diff_file,
            matched_rules,
            ast_grep_hits,
        ),
        semantic_candidates=[],
        rule_sources=sorted({item.source_path for item in matched_rules if item.source_path}),
        context_sources=[],
        usage="starter_only",
        boundary="not_review_boundary",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Pre-analyze a historical commit snapshot for v3 rg-guided AI review."
    )
    parser.add_argument("--repo-path", required=True)
    parser.add_argument("--commit-id", default="")
    parser.add_argument("--base-commit", default="")
    parser.add_argument(
        "--gitlab-mr-url",
        default="",
        help=(
            "GitLab merge request URL. Uses source-diff mode: diff_refs.base_sha.."
            "diff_refs.head_sha and a full snapshot at head_sha."
        ),
    )
    parser.add_argument(
        "--gitlab-token",
        default="",
        help=(
            "GitLab private token. If omitted, GITLAB_TOKEN/GITLAB_PRIVATE_TOKEN/"
            "PRIVATE_TOKEN is used, then saved auth. In MR mode, a missing token "
            "prompts once in an interactive terminal and saves it."
        ),
    )
    parser.add_argument(
        "--save-gitlab-token",
        action="store_true",
        help="Save --gitlab-token to ~/.code-review-auth.json for this GitLab host.",
    )
    parser.add_argument(
        "--gitlab-auth-file",
        default="",
        help="Auth file for saved GitLab tokens. Defaults to ~/.code-review-auth.json.",
    )
    parser.add_argument("--gitlab-timeout", type=int, default=30)
    parser.add_argument(
        "--review-config",
        default="",
        help="Deprecated compatibility flag. Use --rule-config for .luna.yaml.",
    )
    parser.add_argument(
        "--rule-config",
        default="",
        help="Path to .luna.yaml. Defaults to repo root .luna.yaml, then legacy .vibe-review.yaml.",
    )
    parser.add_argument(
        "--ruleset-registry",
        default="",
        help="Path to .luna.rulesets.yaml. Defaults to repo root .luna.rulesets.yaml, then legacy .vibe-review.rulesets.yaml.",
    )
    parser.add_argument(
        "--ruleset-cache-dir",
        default="",
        help="Local cache dir for git/remote rulesets. Defaults to ~/.cache/luna/rulesets.",
    )
    parser.add_argument("--snapshot-dir", default="")
    parser.add_argument("--top-k-rules", type=int, default=0)
    parser.add_argument("--ast-grep-config", default="")
    parser.add_argument("--ast-grep-rules-root", default="")
    parser.add_argument("--ast-grep-runner", default=default_ast_grep_runner(), choices=["docker", "local"])
    parser.add_argument(
        "--context-search-runner",
        default="auto",
        choices=["auto", "rg", "grep", "local", "docker"],
        help=(
            "Context snapshot search runner. auto uses host rg, falling back directly to "
            "host grep if rg is unavailable. docker is accepted for compatibility but no "
            "longer stages a full snapshot."
        ),
    )
    parser.add_argument("--ast-checker-container", default="")
    parser.add_argument("--ast-checker-image", default="")
    parser.add_argument("--docker-ast-grep-version", default="0.42.1")
    args = parser.parse_args()
    if args.ast_grep_runner == "docker" and platform.system().lower() != "linux":
        parser.error("--ast-grep-runner docker is only supported on Linux; use --ast-grep-runner local")
    ast_checker_container = str(args.ast_checker_container or "").strip()
    args.ast_checker_container_auto = False
    if args.ast_grep_runner == "docker" and not ast_checker_container:
        args.ast_checker_container = default_ast_checker_container()
        args.ast_checker_container_auto = True
    else:
        args.ast_checker_container = ast_checker_container
    if not args.commit_id and not args.gitlab_mr_url:
        parser.error("one of --commit-id or --gitlab-mr-url is required")
    if args.gitlab_mr_url and args.commit_id:
        parser.error("--commit-id and --gitlab-mr-url are mutually exclusive")
    if args.gitlab_mr_url and args.base_commit:
        parser.error("--base-commit is derived from GitLab diff_refs when --gitlab-mr-url is used")
    return args


def main() -> None:
    args = parse_args()
    timings = TimingRecorder()
    review_source: Dict[str, object] = {}

    with timings.stage("validate_commit"):
        if args.gitlab_mr_url:
            gitlab_auth_path = (
                Path(args.gitlab_auth_file).expanduser()
                if args.gitlab_auth_file
                else Path.home() / ".code-review-auth.json"
            )
            mr_ref = fetch_gitlab_mr_ref(
                args.gitlab_mr_url,
                token=args.gitlab_token,
                timeout=args.gitlab_timeout,
                auth_path=gitlab_auth_path,
                save_token=args.save_gitlab_token,
                prompt_for_token=True,
            )
            args.commit_id = mr_ref.commit_id
            args.base_commit = mr_ref.base_commit
            review_source = mr_ref.review_source
        repo_path = validate_repo_and_commit(args.repo_path, args.commit_id)
        base_commit = resolve_base_commit(repo_path, args.commit_id, args.base_commit or None)
        commit_meta = get_commit_metadata(repo_path, args.commit_id, base_commit)

    with timings.stage("resolve_paths"):
        output_dir = repo_path / ".code-review"
        output_dir.mkdir(parents=True, exist_ok=True)
        commit_short = commit_meta.commit_id[:12]
        snapshot_dir = Path(args.snapshot_dir).resolve() if args.snapshot_dir else (
            output_dir / "snapshots" / commit_short
        )

    with timings.stage("materialize_snapshot"):
        materialize_commit_snapshot(repo_path, args.commit_id, snapshot_dir, base_commit)

    with timings.stage("load_diff_files"):
        diff_files = load_diff_files(repo_path, snapshot_dir, base_commit, args.commit_id)

    with timings.stage("build_review_entries"):
        review_blocks, ast_contexts, ast_warnings = build_review_blocks(diff_files)

    with timings.stage("load_rule_contexts"):
        default_review_config = create_default_review_config(repo_path)
        ast_grep_config, ast_grep_rules_root, rule_context_info = resolve_effective_ast_grep_inputs(
            args,
            repo_path,
            review_blocks,
            output_dir,
            commit_short,
        )
        ast_grep_full_catalog = rule_context_info["full_catalog"]
        ast_grep_catalog = rule_context_info["enabled_catalog"]
        allowed_rule_ids_by_block = rule_context_info["allowed_rule_ids_by_block"]
        used_rule_config_paths = rule_context_info["rule_config_paths"]
        rule_source_dirs = rule_context_info["rule_source_dirs"]
        block_rule_config_paths = rule_context_info["block_rule_config_paths"]
        block_project_names = rule_context_info["block_project_names"]
        block_matched_path_patterns = rule_context_info["block_matched_path_patterns"]
        block_rulesets = rule_context_info["block_rulesets"]
        block_rule_source_dirs = rule_context_info["block_rule_source_dirs"]

    with timings.stage("scan_ast_grep"):
        ast_grep_hits = []
        ast_grep_warnings = list(rule_context_info.get("warnings", []))
        if args.review_config:
            ast_grep_warnings.append(
                "--review-config is ignored; use --rule-config with .luna.yaml"
            )
        if ast_grep_catalog:
            for rule_ids, grouped_files in group_diff_files_by_enabled_rules(
                diff_files,
                review_blocks,
                allowed_rule_ids_by_block,
            ):
                grouped_hits, grouped_warnings = scan_ast_grep_hits(
                    snapshot_dir,
                    grouped_files,
                    ast_grep_config,
                    runner=args.ast_grep_runner,
                    docker_container=args.ast_checker_container,
                    docker_image=args.ast_checker_image,
                    docker_ast_grep_version=args.docker_ast_grep_version,
                    rule_ids=rule_ids,
                )
                ast_grep_hits.extend(grouped_hits)
                ast_grep_warnings.extend(grouped_warnings)
        else:
            ast_grep_warnings.append(
                f"no ast-grep YAML rules enabled from .luna.yaml rulesets under {ast_grep_rules_root}; recall skipped"
            )

    with timings.stage("build_review_package"):
        file_map = {item.file_path: item for item in diff_files}
        selection_map = {}
        review_plan = {}
        analysis_context = {}
        evidence_packs = {}
        warnings = list(ast_warnings) + list(ast_grep_warnings)
        skipped = []
        rg_snapshot_search = build_rg_snapshot_search_config(
            snapshot_dir,
            runner=args.context_search_runner,
            docker_container=args.ast_checker_container,
            docker_image=args.ast_checker_image,
            docker_ast_grep_version=args.docker_ast_grep_version,
            warnings=warnings,
        )

        matched_rules = build_recalled_rules(
            review_blocks,
            ast_grep_hits,
            ast_grep_catalog,
            {},
            top_k=args.top_k_rules or 20,
            allowed_rule_ids_by_block=allowed_rule_ids_by_block,
        )

        for block in review_blocks:
            review_plan[block.block_id] = ReviewPlan.from_block(
                block,
                parallel_review_threshold=default_review_config.parallel_review_threshold,
            )

            selection = resolve_rule_selection(default_review_config, block.file_path, block.block_id)
            selection_map[block.block_id] = selection

            top_k = args.top_k_rules or selection.max_rules_per_block or default_review_config.max_rules_per_block
            block_rules = matched_rules.get(block.block_id, [])[:top_k]
            matched_rules[block.block_id] = block_rules

            analysis_context[block.block_id] = {
                "review_entry": ReviewEntry.from_block(block).to_dict(),
                "rule_review": {
                    "mode": "matched_rules_truth_check",
                    "targets": [rule.to_dict() for rule in block_rules],
                    "instruction": (
                        "First decide whether each recalled rule is truly violated. "
                        "The rule match is a recall signal, not proof."
                    ),
                },
                "role_review": {
                    "mode": "goal_oriented_open_review",
                    "instruction": (
                        "Run configured role reviews for this block. Treat the block as an entry point; "
                        "use rg over the materialized commit snapshot when caller, callee, field, lock, "
                        "config, protocol, or state context is needed."
                    ),
                    "finding_anchor": "added_lines",
                },
                "context_policy": {
                    "starter_context_only": True,
                    "evidence_packs_are_boundary": False,
                    "preferred_source": str(snapshot_dir),
                    "preferred_backend": "rg_snapshot_search",
                    "preferred_execution": rg_snapshot_search.get("execution", "local"),
                    "rg_scope": "full_snapshot",
                    "rg_command_template": rg_snapshot_search.get("command_template", ""),
                    "must_anchor_findings_on_added_lines": True,
                },
                "recall_backend": "ast-grep",
                "recall_mode": "strong",
                "rule_config_path": block_rule_config_paths.get(block.block_id, ""),
                "project_name": block_project_names.get(block.block_id, ""),
                "matched_path_patterns": block_matched_path_patterns.get(block.block_id, []),
                "rulesets": block_rulesets.get(block.block_id, []),
                "rule_source_dirs": block_rule_source_dirs.get(block.block_id, []),
                "ast_grep_rule_count": len(block_rules),
                "enabled_ast_grep_rule_count": len(
                    allowed_rule_ids_by_block.get(block.block_id, set())
                ),
                "rg_snapshot_search": {
                    "enabled": True,
                    "scope": "full_snapshot",
                    "snapshot_root": str(snapshot_dir),
                    "backend_options": rg_snapshot_search,
                },
            }

            diff_file = file_map.get(block.file_path)
            if diff_file is None:
                skipped.append(f"missing diff file for block {block.block_id}")
                continue
            evidence_packs[block.block_id] = build_starter_evidence_pack(
                block,
                diff_file,
                block_rules,
                ast_grep_hits,
            )

        review_groups = build_review_groups(
            review_blocks,
            matched_rules=matched_rules,
            review_plan=review_plan,
        )
        review_group_coverage = compute_review_group_coverage(review_blocks, review_groups)

    with timings.stage("write_outputs"):
        warnings = list(dict.fromkeys(warnings))
        rule_config_paths_str = ", ".join(sorted(used_rule_config_paths)) if used_rule_config_paths else "<none>"
        rule_recall_stats = compute_rule_recall_stats(matched_rules)
        summary = (
            f"Compared commit {commit_meta.commit_id} against base {base_commit} using a materialized "
            f"snapshot at {snapshot_dir}. Parsed {len(diff_files)} changed code files into "
            f"{len(review_blocks)} review blocks, loaded rule contexts from "
            f"{rule_config_paths_str}, enabled {len(ast_grep_catalog)} of "
            f"{len(ast_grep_full_catalog)} ast-grep YAML rules, recalled "
            f"{rule_recall_stats['total_effective_rule_occurrences']} effective rule occurrences "
            f"({rule_recall_stats['primary_match_occurrences']} primary precise matches, "
            f"{rule_recall_stats['candidate_match_occurrences']} candidate matches; "
            f"{rule_recall_stats['unique_effective_rules']} unique effective rules). "
            f"Context query mode: rg snapshot search over the full materialized commit snapshot."
        )
        if review_source:
            summary = (
                f"Review source: GitLab MR {review_source.get('mr_url', '')} "
                f"({review_source.get('mode', 'source-diff')}); "
                f"base {review_source.get('base_sha', '')}, "
                f"head {review_source.get('head_sha', '')}. "
                + summary
            )

        bundle = ReviewBundle(
            commit=commit_meta,
            repo_path=str(repo_path),
            snapshot_dir=str(snapshot_dir),
            config_path=f"Rule config: {rule_config_paths_str}",
            files=diff_files,
            review_blocks=review_blocks,
            ast_contexts=ast_contexts,
            rule_selection=selection_map,
            review_entries=[ReviewEntry.from_block(block) for block in review_blocks],
            review_anchors=[ReviewAnchor.from_block(block) for block in review_blocks],
            review_contexts={
                block.block_id: ReviewContext.from_block(block)
                for block in review_blocks
            },
            review_plan=review_plan,
            review_groups=review_groups,
            review_group_coverage=review_group_coverage,
            analysis_context=analysis_context,
            review_mode="dual_track_rg_guided",
            rule_review_targets=matched_rules,
            role_review_targets=build_role_review_targets([default_review_config]),
            context_query_protocol=build_context_query_protocol(
                [default_review_config],
                rg_snapshot_search=rg_snapshot_search,
            ),
            matched_rules=matched_rules,
            semantic_candidates=[],
            evidence_packs=evidence_packs,
            summary=summary,
            rule_recall_stats=rule_recall_stats,
            runner_info=build_runner_info(
                args=args,
                ast_grep_config=ast_grep_config,
                ast_grep_rules_root=ast_grep_rules_root,
                ast_grep_rule_count=len(ast_grep_full_catalog),
                enabled_rule_count=len(ast_grep_catalog),
                config_paths=[],
                rule_config_paths=used_rule_config_paths,
                rule_source_dirs=rule_source_dirs,
                rg_snapshot_search=rg_snapshot_search,
                review_source=review_source,
            ),
            review_source=review_source,
            skipped=skipped,
            warnings=warnings,
        )
        bundle.timings = timings.to_dict()

        json_path = output_dir / f"code_review_{commit_short}.json"
        md_path = output_dir / f"code_review_{commit_short}.md"
        index_path = output_dir / f"review_index_{commit_short}.json"
        blocks_dir = output_dir / "blocks" / commit_short
        write_bundle_json(bundle, json_path)
        write_bundle_markdown(bundle, md_path)
        lazy_paths = write_lazy_review_artifacts(bundle, index_path, blocks_dir)

    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")
    print(f"Wrote {lazy_paths['index_path']}")
    print(f"Wrote block packets under {lazy_paths['blocks_dir']}")


if __name__ == "__main__":
    main()
