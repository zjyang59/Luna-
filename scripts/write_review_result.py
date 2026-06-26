import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from reporting import finish_ai_review_timing, inject_ai_review_timing
from reporting import make_review_result_path, resolve_model_name


STATS_SECTION_TITLE = "## 规则召回统计"
STATS_KEYS = {
    "total_effective_rule_occurrences",
    "primary_match_occurrences",
    "candidate_match_occurrences",
    "unique_effective_rules",
    "unique_primary_rules",
    "unique_candidate_rules",
    "blocks_with_effective_rules",
}
VALIDATION_SECTION_TITLE = "## Findings Added-Lines 校验"
FINDING_HEADER_RE = re.compile(r"^\s*####\s+")
SECTION_HEADING_RE = re.compile(r"^\s*#{1,4}\s+")
LEVEL3_HEADING_RE = re.compile(r"^\s*###\s+")
LEVEL123_HEADING_RE = re.compile(r"^\s*#{1,3}\s+")
LOCATION_FIELD_RE = re.compile(r"^\s*-\s+\*\*违反位置\*\*:\s*(.*)$")
TOP_LEVEL_FIELD_RE = re.compile(r"^\s*-\s+\*\*")
LOCATION_REF_RE = re.compile(
    r"`?(?P<file>[A-Za-z0-9_./\\\\-]+)`?:(?P<start>\d+)(?:-(?P<end>\d+))?"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Write final AI review findings markdown into <repo>/.code-review/review_result/."
    )
    parser.add_argument("--repo-path", required=True)
    parser.add_argument("--commit-id", required=True)
    parser.add_argument(
        "--model-name",
        default="",
        help="Model name used for final review markdown naming; falls back to env vars.",
    )
    parser.add_argument(
        "--input-file",
        default="",
        help="Read markdown content from file instead of stdin.",
    )
    parser.add_argument(
        "--ended-at-epoch",
        type=float,
        default=0.0,
        help="Testing hook: override the final AI review end time as epoch seconds.",
    )
    return parser.parse_args()


def load_content(input_file: str) -> str:
    if input_file:
        return Path(input_file).read_text(encoding="utf-8")
    import sys

    return sys.stdin.read()


def _analysis_json_path(repo_path: Path, commit_id: str) -> Path:
    return repo_path / ".code-review" / f"code_review_{commit_id[:12]}.json"


def _load_analysis_json(repo_path: Path, commit_id: str) -> Dict[str, Any]:
    path = _analysis_json_path(repo_path, commit_id)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _compute_stats_from_matched_rules(matched_rules: Any) -> Dict[str, int]:
    if not isinstance(matched_rules, dict):
        return {}

    primary_rule_ids = set()
    candidate_rule_ids = set()
    effective_rule_ids = set()
    primary_occurrences = 0
    candidate_occurrences = 0
    blocks_with_effective_rules = 0

    for block_rules in matched_rules.values():
        if not isinstance(block_rules, list):
            continue
        block_has_effective_rule = False
        for rule in block_rules:
            if not isinstance(rule, dict):
                continue
            rule_id = str(rule.get("rule_id") or "").strip()
            if not rule_id:
                continue
            block_has_effective_rule = True
            effective_rule_ids.add(rule_id)
            if rule.get("match_tier") == "candidate":
                candidate_occurrences += 1
                candidate_rule_ids.add(rule_id)
            else:
                primary_occurrences += 1
                primary_rule_ids.add(rule_id)
        if block_has_effective_rule:
            blocks_with_effective_rules += 1

    return {
        "total_effective_rule_occurrences": primary_occurrences + candidate_occurrences,
        "primary_match_occurrences": primary_occurrences,
        "candidate_match_occurrences": candidate_occurrences,
        "unique_effective_rules": len(effective_rule_ids),
        "unique_primary_rules": len(primary_rule_ids),
        "unique_candidate_rules": len(candidate_rule_ids),
        "blocks_with_effective_rules": blocks_with_effective_rules,
    }


def load_rule_recall_stats(repo_path: Path, commit_id: str) -> Dict[str, int]:
    data = _load_analysis_json(repo_path, commit_id)

    stats = data.get("rule_recall_stats")
    if isinstance(stats, dict) and STATS_KEYS.issubset(stats):
        return {key: int(stats.get(key, 0) or 0) for key in STATS_KEYS}

    return _compute_stats_from_matched_rules(data.get("matched_rules"))


def load_added_lines_map(repo_path: Path, commit_id: str) -> Dict[str, set]:
    data = _load_analysis_json(repo_path, commit_id)

    result: Dict[str, set] = {}
    for block in data.get("review_blocks", []):
        if not isinstance(block, dict):
            continue
        file_path = str(block.get("file_path") or "").replace("\\", "/").lstrip("./")
        if not file_path:
            continue
        added_lines = result.setdefault(file_path, set())
        for line_no in block.get("added_lines", []):
            try:
                added_lines.add(int(line_no))
            except (TypeError, ValueError):
                continue
    return result


def format_rule_recall_stats(stats: Dict[str, int]) -> str:
    return "\n".join(
        [
            STATS_SECTION_TITLE,
            "",
            f"- 有效规则出现次数: {stats.get('total_effective_rule_occurrences', 0)}",
            (
                "- 精准 match（primary）: "
                f"{stats.get('primary_match_occurrences', 0)} 次 / "
                f"{stats.get('unique_primary_rules', 0)} 条去重规则"
            ),
            (
                "- 候选 candidates: "
                f"{stats.get('candidate_match_occurrences', 0)} 次 / "
                f"{stats.get('unique_candidate_rules', 0)} 条去重规则"
            ),
            f"- 去重有效规则数: {stats.get('unique_effective_rules', 0)}",
            f"- 命中有效规则的 review block 数: {stats.get('blocks_with_effective_rules', 0)}",
            "",
            (
                "> 说明: “出现次数”是所有 review block 命中规则的累积值；"
                "“去重规则数”是按 rule_id 去重后的数量。"
            ),
        ]
    )


def inject_rule_recall_stats(markdown: str, stats: Dict[str, int]) -> str:
    if not stats or STATS_SECTION_TITLE in markdown:
        return markdown

    section = format_rule_recall_stats(stats)
    lines = markdown.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("# "):
            insert_at = index + 1
            while insert_at < len(lines) and lines[insert_at] == "":
                insert_at += 1
            updated = lines[:insert_at] + ["", section, ""] + lines[insert_at:]
            return "\n".join(updated) + ("\n" if markdown.endswith("\n") else "")

    return section + "\n\n" + markdown


def _normalize_file_path(repo_path: Path, raw_path: str) -> str:
    path = raw_path.strip().strip("`").replace("\\", "/").lstrip("./")
    if not path:
        return ""
    repo_str = str(repo_path).replace("\\", "/").rstrip("/")
    if path.startswith(repo_str + "/"):
        return path[len(repo_str) + 1 :]
    return path


def _resolve_file_path(
    repo_path: Path,
    raw_path: str,
    added_lines_map: Dict[str, set],
) -> Optional[str]:
    normalized = _normalize_file_path(repo_path, raw_path)
    if not normalized:
        return None
    if normalized in added_lines_map:
        return normalized
    suffix_matches = [path for path in added_lines_map if path.endswith(normalized)]
    if len(suffix_matches) == 1:
        return suffix_matches[0]
    return None


def _extract_location_refs(location_text: str) -> List[Tuple[str, int, int]]:
    refs: List[Tuple[str, int, int]] = []
    for match in LOCATION_REF_RE.finditer(location_text):
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        refs.append((match.group("file"), start, end))
    return refs


def _extract_finding_locations(block_lines: List[str]) -> List[Tuple[str, int, int]]:
    location_lines: List[str] = []
    capture = False
    for line in block_lines:
        match = LOCATION_FIELD_RE.match(line)
        if match:
            capture = True
            trailing = match.group(1).strip()
            if trailing:
                location_lines.append(trailing)
            continue
        if not capture:
            continue
        if TOP_LEVEL_FIELD_RE.match(line) or SECTION_HEADING_RE.match(line):
            break
        stripped = line.strip()
        if stripped:
            location_lines.append(stripped)
    return _extract_location_refs("\n".join(location_lines))


def _finding_hits_added_lines(
    block_lines: List[str],
    repo_path: Path,
    added_lines_map: Dict[str, set],
) -> Tuple[bool, str]:
    locations = _extract_finding_locations(block_lines)
    if not locations:
        return False, "missing parseable violation locations"

    for raw_path, start, end in locations:
        resolved = _resolve_file_path(repo_path, raw_path, added_lines_map)
        if resolved is None:
            continue
        added_lines = added_lines_map.get(resolved, set())
        if any(line_no in added_lines for line_no in range(start, end + 1)):
            return True, ""
    return False, "violation locations do not hit added lines"


def _prune_empty_level3_sections(lines: List[str]) -> List[str]:
    pruned: List[str] = []
    index = 0
    while index < len(lines):
        if not LEVEL3_HEADING_RE.match(lines[index]):
            pruned.append(lines[index])
            index += 1
            continue
        next_index = index + 1
        has_findings = False
        while next_index < len(lines) and not LEVEL123_HEADING_RE.match(lines[next_index]):
            if FINDING_HEADER_RE.match(lines[next_index]):
                has_findings = True
            next_index += 1
        if has_findings:
            pruned.extend(lines[index:next_index])
        index = next_index
    return pruned


def _collapse_blank_lines(lines: List[str]) -> List[str]:
    collapsed: List[str] = []
    blank_count = 0
    for line in lines:
        if line.strip():
            blank_count = 0
            collapsed.append(line)
            continue
        blank_count += 1
        if blank_count <= 2:
            collapsed.append("")
    while collapsed and not collapsed[-1].strip():
        collapsed.pop()
    return collapsed


def filter_findings_by_added_lines(
    markdown: str,
    repo_path: Path,
    added_lines_map: Dict[str, set],
) -> Tuple[str, List[str]]:
    if not markdown.strip() or not added_lines_map:
        return markdown, []

    lines = markdown.splitlines()
    filtered_reasons: List[str] = []
    kept_lines: List[str] = []
    index = 0
    while index < len(lines):
        if not FINDING_HEADER_RE.match(lines[index]):
            kept_lines.append(lines[index])
            index += 1
            continue
        end_index = index + 1
        while end_index < len(lines) and not SECTION_HEADING_RE.match(lines[end_index]):
            end_index += 1
        finding_lines = lines[index:end_index]
        keep_finding, reason = _finding_hits_added_lines(
            finding_lines,
            repo_path,
            added_lines_map,
        )
        if keep_finding:
            kept_lines.extend(finding_lines)
        else:
            filtered_reasons.append(reason)
        index = end_index

    kept_lines = _collapse_blank_lines(_prune_empty_level3_sections(kept_lines))
    filtered_markdown = "\n".join(kept_lines)
    if markdown.endswith("\n"):
        filtered_markdown += "\n"
    return filtered_markdown, filtered_reasons


def format_validation_summary(filtered_reasons: List[str]) -> str:
    counts: Dict[str, int] = {}
    for reason in filtered_reasons:
        counts[reason] = counts.get(reason, 0) + 1
    details = [
        f"- 已过滤 findings 数: {len(filtered_reasons)}",
    ]
    for reason, count in sorted(counts.items()):
        details.append(f"- {reason}: {count}")
    return "\n".join([VALIDATION_SECTION_TITLE, "", *details])


def inject_validation_summary(markdown: str, filtered_reasons: List[str]) -> str:
    if not filtered_reasons or VALIDATION_SECTION_TITLE in markdown:
        return markdown

    section = format_validation_summary(filtered_reasons)
    lines = markdown.splitlines()
    if STATS_SECTION_TITLE in markdown:
        for index, line in enumerate(lines):
            if line == STATS_SECTION_TITLE:
                insert_at = index + 1
                while insert_at < len(lines) and not lines[insert_at].startswith("## "):
                    insert_at += 1
                updated = lines[:insert_at] + ["", section, ""] + lines[insert_at:]
                return "\n".join(updated) + ("\n" if markdown.endswith("\n") else "")
    for index, line in enumerate(lines):
        if line.startswith("# "):
            insert_at = index + 1
            while insert_at < len(lines) and lines[insert_at] == "":
                insert_at += 1
            updated = lines[:insert_at] + ["", section, ""] + lines[insert_at:]
            return "\n".join(updated) + ("\n" if markdown.endswith("\n") else "")
    return section + "\n\n" + markdown


def _run_command(cmd: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(cmd),
        text=True,
        capture_output=True,
        check=False,
    )


def _safe_rmtree(path: Path) -> bool:
    try:
        if path.exists() or path.is_symlink():
            shutil.rmtree(path)
            return True
    except OSError:
        return False
    return False


def _path_is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _looks_like_isolated_docker_ast_root(path: Path, host_root: Optional[Path] = None) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if host_root is not None:
        try:
            relative = resolved.relative_to(host_root.resolve())
        except (OSError, ValueError):
            return False
        return len(relative.parts) == 1 and relative.parts[0].isdigit()
    parts = resolved.parts
    if len(parts) != 5:
        return False
    if parts[1] != "data" or parts[3] != "ast":
        return False
    return bool(parts[2]) and parts[4].isdigit()


def cleanup_review_runtime_artifacts(repo_path: Path, commit_id: str) -> List[str]:
    data = _load_analysis_json(repo_path, commit_id)
    if not data:
        return []

    cleaned: List[str] = []
    snapshot_dir = str(data.get("snapshot_dir") or "").strip()
    if snapshot_dir:
        snapshot_path = Path(snapshot_dir)
        repo_snapshot_root = repo_path / ".code-review" / "snapshots"
        if _path_is_under(snapshot_path, repo_snapshot_root) and _safe_rmtree(snapshot_path):
            cleaned.append(f"snapshot:{snapshot_path}")

    protocol = data.get("context_query_protocol") or {}
    backend_options = {}
    if isinstance(protocol, dict):
        backend_options = (
            protocol.get("backend_options", {}).get("rg_snapshot_search", {})
            if isinstance(protocol.get("backend_options"), dict)
            else {}
        )
    host_staged = ""
    if isinstance(backend_options, dict):
        host_staged = str(backend_options.get("host_staged_snapshot_root") or "").strip()

    runner_info = data.get("runner_info") or {}
    if not isinstance(runner_info, dict):
        runner_info = {}

    effective_rules_root = repo_path / ".code-review" / "effective-rules"
    expected_effective_rules_run_dir = effective_rules_root / commit_id[:12]
    ast_grep_rules_root = str(runner_info.get("ast_grep_rules_root") or "").strip()
    if ast_grep_rules_root:
        ast_grep_rules_path = Path(ast_grep_rules_root)
        effective_rules_run_dir = ast_grep_rules_path.parent
        if (
            ast_grep_rules_path.name == "rules"
            and effective_rules_run_dir.resolve() == expected_effective_rules_run_dir.resolve()
            and _safe_rmtree(effective_rules_run_dir)
        ):
            cleaned.append(f"effective_rules:{effective_rules_run_dir}")

    docker_ast_root = str(runner_info.get("docker_ast_root") or "").strip()
    docker_ast_root_path = Path(docker_ast_root) if docker_ast_root else None
    docker_ast_host_root = str(runner_info.get("docker_ast_host_root") or "").strip()
    docker_ast_host_root_path = Path(docker_ast_host_root) if docker_ast_host_root else None

    if host_staged and docker_ast_root_path:
        host_staged_path = Path(host_staged)
        if _path_is_under(host_staged_path, docker_ast_root_path) and _safe_rmtree(host_staged_path):
            cleaned.append(f"host_staged_snapshot:{host_staged_path}")

        if docker_ast_root_path and _looks_like_isolated_docker_ast_root(
            docker_ast_root_path,
            docker_ast_host_root_path,
        ):
            if _safe_rmtree(docker_ast_root_path):
                cleaned.append(f"docker_ast_root:{docker_ast_root_path}")

    return cleaned


def main() -> None:
    args = parse_args()
    repo_path = Path(args.repo_path).resolve()
    model_name = resolve_model_name(args.model_name)
    output_path = make_review_result_path(repo_path, model_name, args.commit_id)
    content = load_content(args.input_file)
    if not content.strip():
        raise SystemExit("review result content is empty")
    content, filtered_reasons = filter_findings_by_added_lines(
        content,
        repo_path,
        load_added_lines_map(repo_path, args.commit_id),
    )
    content = inject_rule_recall_stats(
        content,
        load_rule_recall_stats(repo_path, args.commit_id),
    )
    content = inject_ai_review_timing(
        content,
        finish_ai_review_timing(
            repo_path=repo_path,
            commit_id=args.commit_id,
            model_name=model_name,
            ended_at_epoch_seconds=args.ended_at_epoch,
        ),
    )
    content = inject_validation_summary(content, filtered_reasons)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
    if filtered_reasons:
        print(
            "Filtered findings by added_lines validation: "
            + ", ".join(filtered_reasons)
        )
    cleaned = cleanup_review_runtime_artifacts(repo_path, args.commit_id)
    for item in cleaned:
        print(f"Cleaned {item}")
    print(f"Wrote {output_path}")
    print("\nReview result content:\n")
    print(content, end="" if content.endswith("\n") else "\n")


if __name__ == "__main__":
    main()
