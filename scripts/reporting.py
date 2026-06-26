import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from models import MatchedRule, ReviewBundle
from review_groups import review_group_by_block_id


def _sanitize_filename_part(value: str) -> str:
    value = (value or "unknown").strip()
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", value)
    value = value.strip(".-")
    return value or "unknown"


def resolve_model_name(model_name: str = "") -> str:
    """Resolve the current model name from CLI input or common env vars."""
    if model_name:
        return model_name
    for key in ("CODE_REVIEW_MODEL", "CODEX_MODEL", "OPENAI_MODEL", "MODEL"):
        value = os.environ.get(key)
        if value:
            return value
    return "unknown-model"


def make_review_result_path(
    repo_path: Path,
    model_name: str,
    commit_id: str,
    timestamp: Optional[datetime] = None,
) -> Path:
    ts = timestamp or datetime.now()
    time_part = ts.strftime("%Y%m%d%H%M")
    safe_model = _sanitize_filename_part(model_name)
    safe_commit = _sanitize_filename_part(commit_id)
    return repo_path / ".code-review" / "review_result" / f"{safe_model}-{safe_commit}-{time_part}.md"


def compute_rule_recall_stats(
    matched_rules: Dict[str, List[MatchedRule]]
) -> Dict[str, int]:
    primary_rule_ids = set()
    candidate_rule_ids = set()
    effective_rule_ids = set()
    primary_occurrences = 0
    candidate_occurrences = 0
    blocks_with_effective_rules = 0

    for block_rules in matched_rules.values():
        if block_rules:
            blocks_with_effective_rules += 1
        for rule in block_rules:
            tier = getattr(rule, "match_tier", "primary") or "primary"
            effective_rule_ids.add(rule.rule_id)
            if tier == "candidate":
                candidate_occurrences += 1
                candidate_rule_ids.add(rule.rule_id)
            else:
                primary_occurrences += 1
                primary_rule_ids.add(rule.rule_id)

    return {
        "total_effective_rule_occurrences": primary_occurrences + candidate_occurrences,
        "primary_match_occurrences": primary_occurrences,
        "candidate_match_occurrences": candidate_occurrences,
        "unique_effective_rules": len(effective_rule_ids),
        "unique_primary_rules": len(primary_rule_ids),
        "unique_candidate_rules": len(candidate_rule_ids),
        "blocks_with_effective_rules": blocks_with_effective_rules,
    }


def write_bundle_json(bundle: ReviewBundle, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(bundle.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _lazy_artifact_name(block_id: str, index: int) -> str:
    return f"{index + 1:04d}-{_sanitize_filename_part(block_id)}"


def _entry_map(bundle: ReviewBundle) -> Dict[str, Dict[str, Any]]:
    return {entry.block_id: entry.to_dict() for entry in bundle.review_entries}


def _dict_map(values: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {
        key: value.to_dict() if hasattr(value, "to_dict") else value
        for key, value in values.items()
    }


def _list_dict(values: List[Any]) -> List[Dict[str, Any]]:
    return [
        value.to_dict() if hasattr(value, "to_dict") else value
        for value in values
    ]


def _build_block_packet(
    bundle: ReviewBundle,
    block,
    entry: Dict[str, Any],
    group_by_block: Dict[str, Any] = None,
) -> Dict[str, Any]:
    group_by_block = group_by_block or {}
    block_rules = bundle.rule_review_targets.get(block.block_id, [])
    matched_rules = bundle.matched_rules.get(block.block_id, [])
    evidence = bundle.evidence_packs.get(block.block_id)
    review_plan = bundle.review_plan.get(block.block_id)
    analysis_context = bundle.analysis_context.get(block.block_id, {})
    review_group = group_by_block.get(block.block_id)
    return {
        "schema_version": "v3.lazy-review-block.1",
        "block_id": block.block_id,
        "review_group": review_group.to_dict() if review_group else {},
        "commit": bundle.commit.to_dict(),
        "repo_path": bundle.repo_path,
        "snapshot_dir": bundle.snapshot_dir,
        "review_mode": bundle.review_mode,
        "review_source": bundle.review_source,
        "review_entry": entry,
        "review_block": block.to_dict(),
        "rule_review_targets": [rule.to_dict() for rule in block_rules],
        "matched_rules": [rule.to_dict() for rule in matched_rules],
        "role_review_targets": _list_dict(bundle.role_review_targets),
        "context_query_protocol": bundle.context_query_protocol.to_dict(),
        "analysis_context": analysis_context,
        "review_plan": review_plan.to_dict() if review_plan else {},
        "evidence_pack": evidence.to_dict() if evidence else {},
        "instructions": [
            "Use this block packet as the review input.",
            "Treat the block as the entry point, not the context boundary.",
            "Use rg_snapshot_search against the full materialized commit snapshot for caller, callee, field, lock, config, protocol, state, and test context.",
            "Judge rule_review_targets as recall signals, not proof.",
            "Only output findings whose violation location hits review_entry.added_lines.",
        ],
    }


def _render_block_packet_markdown(packet: Dict[str, Any]) -> str:
    entry = packet["review_entry"]
    protocol = packet["context_query_protocol"]
    backend_options = protocol.get("backend_options", {}).get("rg_snapshot_search", {})
    command_template = ""
    if isinstance(backend_options, dict):
        command_template = str(backend_options.get("command_template") or "")
    lines = [
        f"# Review Block - {packet['block_id']}",
        "",
        "Use this block packet as the review input. Treat this block as the entry point, not the context boundary.",
        "",
        "## Entry",
        "",
        f"- File: `{entry.get('file_path', '')}`",
        f"- Scope: `{entry.get('scope_kind', '')}` / `{entry.get('scope_name', '')}`",
        f"- Lines: {entry.get('start_line', '')}-{entry.get('end_line', '')}",
        f"- Added lines: `{','.join(str(line) for line in entry.get('added_lines', []))}`",
    ]
    added_calls = entry.get("added_calls") or []
    if added_calls:
        lines.append(f"- Added calls: `{', '.join(str(item) for item in added_calls)}`")
    lines.extend(
        [
            "",
            "## Context Query",
            "",
            f"- Backend: `{protocol.get('primary_backend', 'rg_snapshot_search')}`",
            f"- Snapshot: `{packet.get('snapshot_dir', '')}`",
        ]
    )
    if command_template:
        lines.append(f"- Command template: `{command_template}`")
    lines.extend(
        [
            "",
            "## Rule Review Targets",
            "",
        ]
    )
    rules = packet.get("rule_review_targets") or []
    if rules:
        for rule in rules:
            lines.append(
                "- "
                f"`{rule.get('rule_id', '')}` "
                f"({rule.get('kind', '')}, {rule.get('severity', '')}) "
                f"from `{rule.get('source_path', '')}`"
            )
    else:
        lines.append("- None")
    roles = packet.get("role_review_targets") or []
    if roles:
        lines.extend(["", "## Role Review Targets", ""])
        for role in roles:
            lines.append(f"- `{role.get('role_id', '')}`: {role.get('objective', '')}")
    snippet = entry.get("added_only_snippet") or ""
    if snippet:
        lines.extend(["", "## Added-Only Snippet", "", "```text", snippet, "```"])
    return "\n".join(lines) + "\n"


def write_lazy_review_artifacts(
    bundle: ReviewBundle,
    index_path: Path,
    blocks_dir: Path,
) -> Dict[str, Any]:
    """Write a small index plus one review packet per block for lazy AI loading."""
    index_path.parent.mkdir(parents=True, exist_ok=True)
    blocks_dir.mkdir(parents=True, exist_ok=True)

    entry_by_block = _entry_map(bundle)
    rule_selection = _dict_map(bundle.rule_selection)
    group_by_block = review_group_by_block_id(bundle.review_groups)
    blocks = []
    block_paths = {}
    for index, block in enumerate(bundle.review_blocks):
        name = _lazy_artifact_name(block.block_id, index)
        block_json = blocks_dir / f"{name}.json"
        block_md = blocks_dir / f"{name}.md"
        entry = entry_by_block.get(block.block_id) or {}
        packet = _build_block_packet(bundle, block, entry, group_by_block)
        block_json.write_text(
            json.dumps(packet, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        block_md.write_text(_render_block_packet_markdown(packet), encoding="utf-8")
        block_paths[block.block_id] = {
            "json_path": str(block_json),
            "markdown_path": str(block_md),
        }
        review_plan = bundle.review_plan.get(block.block_id)
        review_group = group_by_block.get(block.block_id)
        blocks.append(
            {
                "block_id": block.block_id,
                "review_group_id": review_group.group_id if review_group else "",
                "file_path": block.file_path,
                "language": block.language,
                "scope_kind": block.scope_kind,
                "scope_name": block.scope_name,
                "start_line": block.start_line,
                "end_line": block.end_line,
                "added_lines": list(block.added_lines),
                "added_calls": list(entry.get("added_calls", [])),
                "changed_symbols": list(entry.get("changed_symbols", [])),
                "matched_rule_count": len(bundle.rule_review_targets.get(block.block_id, [])),
                "parallel_review": bool(
                    review_plan.parallel_review if review_plan else False
                ),
                "line_count": int(review_plan.line_count if review_plan else 0),
                "rule_selection": rule_selection.get(block.block_id, {}),
                "json_path": str(block_json),
                "markdown_path": str(block_md),
            }
        )

    block_paths_by_group = {}
    for group in bundle.review_groups:
        block_paths_by_group[group.group_id] = [
            block_paths[block_id]
            for block_id in group.block_ids
            if block_id in block_paths
        ]
    review_groups = []
    for group in bundle.review_groups:
        group_data = group.to_dict()
        group_data["block_packet_paths"] = block_paths_by_group.get(group.group_id, [])
        review_groups.append(group_data)

    index_data = {
        "schema_version": "v3.lazy-review-index.1",
        "commit": bundle.commit.to_dict(),
        "repo_path": bundle.repo_path,
        "snapshot_dir": bundle.snapshot_dir,
        "config_path": bundle.config_path,
        "review_mode": bundle.review_mode,
        "review_source": bundle.review_source,
        "summary": bundle.summary,
        "loading_policy": {
            "first_read": "review_index",
            "then_read": "review_groups[].block_packet_paths for the group being reviewed",
            "avoid_full_json_by_default": True,
            "full_json_is_compatibility_artifact": True,
            "evidence_packs_are_boundary": False,
            "must_anchor_findings_on_added_lines": True,
        },
        "review_groups": review_groups,
        "review_group_coverage": bundle.review_group_coverage,
        "context_query_protocol": bundle.context_query_protocol.to_dict(),
        "role_review_targets": _list_dict(bundle.role_review_targets),
        "rule_recall_stats": bundle.rule_recall_stats or compute_rule_recall_stats(bundle.matched_rules),
        "runner_info": bundle.runner_info,
        "timings": bundle.timings,
        "blocks_dir": str(blocks_dir),
        "blocks": blocks,
        "skipped": bundle.skipped,
        "warnings": bundle.warnings,
    }
    index_path.write_text(
        json.dumps(index_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "index_path": str(index_path),
        "blocks_dir": str(blocks_dir),
        "block_paths": block_paths,
    }


def write_bundle_markdown(bundle: ReviewBundle, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    stats = bundle.rule_recall_stats or compute_rule_recall_stats(bundle.matched_rules)
    lines = []
    lines.append(f"# Code Review Pre-Analysis - {bundle.commit.commit_id}")
    lines.append("")
    lines.append("## Commit")
    lines.append("")
    lines.append(f"- Subject: {bundle.commit.subject}")
    lines.append(f"- Author: {bundle.commit.author}")
    lines.append(f"- Base: {bundle.commit.base_commit}")
    lines.append(f"- Snapshot: `{bundle.snapshot_dir}`")
    lines.append(f"- Review Config: `{bundle.config_path}`")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append(bundle.summary)
    lines.append("")
    lines.append(f"- Review Mode: `{bundle.review_mode}`")
    lines.append("- Rule Recall Backend: `ast-grep`")
    if bundle.runner_info:
        lines.append(
            "- Runner: "
            f"`{bundle.runner_info.get('ast_grep_runner', '')}`; "
            f"rules `{bundle.runner_info.get('enabled_ast_grep_rule_count', 0)}`/"
            f"`{bundle.runner_info.get('ast_grep_rule_count', 0)}`; "
            f"context `{bundle.runner_info.get('context_backend', 'rg_snapshot_search')}`"
        )
    if bundle.context_query_protocol:
        lines.append(
            "- Context Query: "
            f"primary `{bundle.context_query_protocol.primary_backend}`, "
            f"fallback `{', '.join(bundle.context_query_protocol.fallback_backends)}`, "
            f"budget `{bundle.context_query_protocol.query_budget_per_block}` queries/block"
        )
        backend_options = bundle.context_query_protocol.backend_options.get(
            "rg_snapshot_search",
            {},
        )
        command_template = backend_options.get("command_template") if isinstance(
            backend_options,
            dict,
        ) else ""
        if command_template:
            lines.append(f"- RG Command: `{command_template}`")
    if bundle.role_review_targets:
        role_names = ", ".join(
            f"{role.role_id}" for role in bundle.role_review_targets
        )
        lines.append(f"- Role Review Targets: `{role_names}`")
    lines.append("")
    if bundle.timings:
        lines.append("## Timing")
        lines.append("")
        lines.append(f"- Total: {float(bundle.timings.get('total_seconds', 0.0)):.3f}s")
        for stage in bundle.timings.get("stages", []):
            name = str(stage.get("name", "unknown"))
            seconds = float(stage.get("seconds", 0.0))
            status = str(stage.get("status", "ok"))
            suffix = "" if status == "ok" else f" ({status})"
            lines.append(f"- {name}: {seconds:.3f}s{suffix}")
        lines.append("")
    lines.append("## 规则召回统计")
    lines.append("")
    lines.append(
        "- 有效规则出现次数: "
        f"{stats.get('total_effective_rule_occurrences', 0)}"
    )
    lines.append(
        "- 精准 match（primary）: "
        f"{stats.get('primary_match_occurrences', 0)} 次 / "
        f"{stats.get('unique_primary_rules', 0)} 条去重规则"
    )
    lines.append(
        "- 候选 candidates: "
        f"{stats.get('candidate_match_occurrences', 0)} 次 / "
        f"{stats.get('unique_candidate_rules', 0)} 条去重规则"
    )
    lines.append(
        "- 去重有效规则数: "
        f"{stats.get('unique_effective_rules', 0)}"
    )
    lines.append(
        "- 命中有效规则的 review block 数: "
        f"{stats.get('blocks_with_effective_rules', 0)} / "
        f"{len(bundle.review_blocks)}"
    )
    lines.append("")
    if bundle.review_groups:
        coverage = bundle.review_group_coverage or {}
        lines.append("## Review Groups")
        lines.append("")
        lines.append(
            "- Coverage: "
            f"{coverage.get('covered_blocks', 0)} / "
            f"{coverage.get('total_blocks', len(bundle.review_blocks))} blocks"
        )
        for group in bundle.review_groups:
            lines.append(
                "- "
                f"`{group.group_id}` "
                f"[{group.priority}/{group.review_depth}] "
                f"{len(group.block_ids)} blocks, "
                f"{group.matched_rule_count} matched rules, "
                f"{group.added_lines_count} added lines"
            )
        lines.append("")
    lines.append("## Review Blocks")
    lines.append("")
    for block in bundle.review_blocks:
        selection = bundle.rule_selection.get(block.block_id)
        evidence = bundle.evidence_packs.get(block.block_id)
        matched_rules = bundle.matched_rules.get(block.block_id, [])
        entry = next(
            (item for item in bundle.review_entries if item.block_id == block.block_id),
            None,
        )
        lines.append(f"### {block.block_id}")
        lines.append("")
        lines.append(f"- File: `{block.file_path}`")
        lines.append(f"- Scope: `{block.scope_kind}` / `{block.scope_name}`")
        lines.append(f"- Lines: {block.start_line}-{block.end_line}")
        lines.append(f"- Added lines: `{','.join(str(line) for line in block.added_lines)}`")
        if entry and entry.added_calls:
            lines.append(f"- Added calls: `{', '.join(entry.added_calls)}`")
        lines.append("- Review entry: use this block as the starting point, not as the context boundary.")
        if selection:
            lines.append(f"- Max rules per block: {selection.max_rules_per_block}")
            if selection.matched_path_rules:
                lines.append(f"- Path rules: {', '.join(selection.matched_path_rules)}")
        if matched_rules:
            lines.append("- Matched rules:")
            for rule in matched_rules:
                rel = rule.relevance_score if hasattr(rule, "relevance_score") else 0.0
                tier = rule.match_tier if hasattr(rule, "match_tier") else "primary"
                combined = rule.score + rel
                tier_tag = " [candidate]" if tier == "candidate" else ""
                line = (
                    f"  - [{rule.category}] `{rule.rule_id}` "
                    f"({rule.kind}, {rule.severity}, "
                    f"signal={rule.score:.1f}, relevance={rel:+.1f}, "
                    f"combined={combined:.1f}){tier_tag}"
                )
                lines.append(line)
                reasons = rule.relevance_reasons if hasattr(rule, "relevance_reasons") else []
                for reason in reasons[:3]:
                    lines.append(f"    - {reason}")
                for check in rule.checks[:3]:
                    lines.append(f"    - check: {check}")
                for signal in rule.matched_signals[:2]:
                    lines.append(f"    - signal: `{signal}`")
        if block.added_only_snippet:
            lines.append("")
            lines.append("Added-only snippet:")
            lines.append("")
            lines.append("```text")
            lines.append(block.added_only_snippet)
            lines.append("```")
        if evidence and evidence.ast_grep_matches:
            lines.append("")
            lines.append("ast-grep matches:")
            for match in evidence.ast_grep_matches[:5]:
                lines.append(
                    "- "
                    f"`{match.get('rule_id', '')}` at "
                    f"`{match.get('file_path', '')}:"
                    f"{match.get('start_line', '')}-{match.get('end_line', '')}`"
                )
                snippet = str(match.get("snippet") or "").strip()
                if snippet:
                    lines.append("```text")
                    lines.append(snippet)
                    lines.append("```")
        lines.append("")
    if bundle.warnings:
        lines.append("## Warnings")
        lines.append("")
        for warning in bundle.warnings:
            lines.append(f"- {warning}")
        lines.append("")
    if bundle.skipped:
        lines.append("## Skipped")
        lines.append("")
        for item in bundle.skipped:
            lines.append(f"- {item}")
    output_path.write_text("\n".join(lines), encoding="utf-8")


# ---- AI review timing ----

import json
from datetime import datetime, timezone
from pathlib import Path
from time import time
from typing import Any, Dict


AI_REVIEW_TIMING_SECTION_TITLE = "## AI Review Timing"


def ai_review_timing_path(repo_path: Path, commit_id: str) -> Path:
    return repo_path / ".code-review" / f"ai_review_timing_{commit_id[:12]}.json"


def _format_epoch(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).isoformat()


def _write_timing(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def start_ai_review_timing(
    repo_path: Path,
    commit_id: str,
    model_name: str,
    started_at_epoch_seconds: float = 0.0,
) -> Dict[str, Any]:
    started_at = started_at_epoch_seconds or time()
    data = {
        "commit_id": commit_id,
        "model_name": model_name,
        "started_at": _format_epoch(started_at),
        "started_at_epoch_seconds": started_at,
        "status": "started",
    }
    _write_timing(ai_review_timing_path(repo_path, commit_id), data)
    return data


def finish_ai_review_timing(
    repo_path: Path,
    commit_id: str,
    model_name: str,
    ended_at_epoch_seconds: float = 0.0,
) -> Dict[str, Any]:
    path = ai_review_timing_path(repo_path, commit_id)
    if not path.exists():
        return {}

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    started_at = data.get("started_at_epoch_seconds")
    try:
        started_at_float = float(started_at)
    except (TypeError, ValueError):
        return {}

    ended_at = ended_at_epoch_seconds or time()
    elapsed = max(0.0, ended_at - started_at_float)
    data.update(
        {
            "commit_id": commit_id,
            "model_name": model_name or str(data.get("model_name") or ""),
            "ended_at": _format_epoch(ended_at),
            "ended_at_epoch_seconds": ended_at,
            "elapsed_seconds": round(elapsed, 3),
            "elapsed_milliseconds": int(round(elapsed * 1000)),
            "status": "completed",
        }
    )
    _write_timing(path, data)
    return data


def format_ai_review_timing(timing: Dict[str, Any]) -> str:
    return "\n".join(
        [
            AI_REVIEW_TIMING_SECTION_TITLE,
            "",
            f"- Model: `{timing.get('model_name', '')}`",
            f"- Started: `{timing.get('started_at', '')}`",
            f"- Ended: `{timing.get('ended_at', '')}`",
            f"- Elapsed: {float(timing.get('elapsed_seconds', 0.0)):.3f}s",
        ]
    )


def inject_ai_review_timing(markdown: str, timing: Dict[str, Any]) -> str:
    if not timing or AI_REVIEW_TIMING_SECTION_TITLE in markdown:
        return markdown

    section = format_ai_review_timing(timing)
    lines = markdown.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("# "):
            insert_at = index + 1
            while insert_at < len(lines) and lines[insert_at] == "":
                insert_at += 1
            updated = lines[:insert_at] + ["", section, ""] + lines[insert_at:]
            return "\n".join(updated) + ("\n" if markdown.endswith("\n") else "")

    return section + "\n\n" + markdown



# ---- pre-analysis timing ----

from contextlib import contextmanager
from time import perf_counter
from typing import Callable, Dict, Iterator, List


class TimingRecorder:
    def __init__(self, clock: Callable[[], float] = perf_counter) -> None:
        self._clock = clock
        self._started_at = self._clock()
        self._stages: List[Dict[str, object]] = []

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started_at = self._clock()
        status = "ok"
        try:
            yield
        except Exception:
            status = "failed"
            raise
        finally:
            elapsed = self._clock() - started_at
            self._stages.append(
                {
                    "name": name,
                    "seconds": round(elapsed, 3),
                    "milliseconds": int(round(elapsed * 1000)),
                    "status": status,
                }
            )

    def to_dict(self) -> Dict[str, object]:
        elapsed = self._clock() - self._started_at
        return {
            "total_seconds": round(elapsed, 3),
            "total_milliseconds": int(round(elapsed * 1000)),
            "stages": list(self._stages),
        }
