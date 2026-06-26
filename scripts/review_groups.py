import re
from collections import Counter, OrderedDict
from dataclasses import dataclass
from typing import Dict, Iterable, List, Sequence, Tuple

from models import MatchedRule, ReviewBlock, ReviewGroup, ReviewPlan


@dataclass(frozen=True)
class _BlockTriage:
    block: ReviewBlock
    priority: str
    review_depth: str
    bucket: str
    reason: str
    matched_rule_count: int
    line_count: int


def compute_review_group_coverage(
    review_blocks: Sequence[ReviewBlock],
    review_groups: Sequence[ReviewGroup],
) -> Dict[str, object]:
    expected = [block.block_id for block in review_blocks]
    expected_set = set(expected)
    seen: List[str] = []
    for group in review_groups:
        seen.extend(group.block_ids)

    counts = Counter(seen)
    missing = [block_id for block_id in expected if counts.get(block_id, 0) == 0]
    duplicates = sorted(block_id for block_id, count in counts.items() if count > 1)
    unknown = sorted(block_id for block_id in counts if block_id not in expected_set)
    covered = len([block_id for block_id in expected if counts.get(block_id, 0) == 1])
    return {
        "total_blocks": len(expected),
        "covered_blocks": covered,
        "missing_blocks": missing,
        "duplicate_blocks": duplicates,
        "unknown_blocks": unknown,
    }


def build_review_groups(
    review_blocks: Sequence[ReviewBlock],
    matched_rules: Dict[str, Sequence[MatchedRule]] = None,
    review_plan: Dict[str, ReviewPlan] = None,
    max_blocks_per_group: int = 12,
) -> List[ReviewGroup]:
    """Build scheduling groups from existing structural signals only.

    The planner intentionally does not infer business risk from code text or
    language-specific keywords. It keeps AST blocks as finding anchors and only
    groups blocks for AI loading/scheduling.
    """
    matched_rules = matched_rules or {}
    review_plan = review_plan or {}
    triages = [
        _triage_block(
            block,
            matched_rules=matched_rules.get(block.block_id, []),
            plan=review_plan.get(block.block_id),
        )
        for block in review_blocks
    ]

    buckets: "OrderedDict[Tuple[str, str, str, str], List[_BlockTriage]]" = OrderedDict()
    for triage in triages:
        block = triage.block
        key = (triage.review_depth, triage.priority, block.file_path, triage.bucket)
        buckets.setdefault(key, []).append(triage)

    groups: List[ReviewGroup] = []
    for (_review_depth, _priority, _file_path, _bucket), items in buckets.items():
        for chunk in _chunks(items, max_blocks_per_group):
            groups.append(_make_group(len(groups) + 1, chunk))
    return groups


def review_group_by_block_id(review_groups: Sequence[ReviewGroup]) -> Dict[str, ReviewGroup]:
    result: Dict[str, ReviewGroup] = {}
    for group in review_groups:
        for block_id in group.block_ids:
            result[block_id] = group
    return result


def _triage_block(
    block: ReviewBlock,
    matched_rules: Sequence[MatchedRule],
    plan: ReviewPlan = None,
) -> _BlockTriage:
    matched_rule_count = len(matched_rules)
    line_count = int(plan.line_count if plan else max(0, block.end_line - block.start_line + 1))
    if not block.added_lines:
        return _BlockTriage(
            block=block,
            priority="P3",
            review_depth="skip",
            bucket="no-added-lines",
            reason="no effective added lines",
            matched_rule_count=matched_rule_count,
            line_count=line_count,
        )
    if matched_rule_count:
        return _BlockTriage(
            block=block,
            priority="P0",
            review_depth="full",
            bucket=_scope_bucket(block),
            reason="has matched rules",
            matched_rule_count=matched_rule_count,
            line_count=line_count,
        )
    if bool(plan.parallel_review if plan else False):
        return _BlockTriage(
            block=block,
            priority="P1",
            review_depth="full",
            bucket=_scope_bucket(block),
            reason="large block marked parallel_review by existing review_plan",
            matched_rule_count=matched_rule_count,
            line_count=line_count,
        )
    return _BlockTriage(
        block=block,
        priority="P2",
        review_depth="standard",
        bucket="same-file-ordinary-change",
        reason="ordinary changed block without matched rules",
        matched_rule_count=matched_rule_count,
        line_count=line_count,
    )


def _scope_bucket(block: ReviewBlock) -> str:
    return f"{block.scope_kind}:{block.scope_name}"


def _chunks(items: Sequence[_BlockTriage], max_blocks_per_group: int) -> Iterable[Sequence[_BlockTriage]]:
    limit = max(1, int(max_blocks_per_group or 12))
    for start in range(0, len(items), limit):
        yield items[start : start + limit]


def _make_group(sequence: int, triages: Sequence[_BlockTriage]) -> ReviewGroup:
    first = triages[0]
    blocks = [item.block for item in triages]
    files = sorted({block.file_path for block in blocks})
    languages = sorted({block.language for block in blocks if block.language})
    title = _title(first.review_depth, files, blocks)
    return ReviewGroup(
        group_id=f"group-{sequence:03d}-{_slug(title)}",
        title=title,
        priority=first.priority,
        review_depth=first.review_depth,
        block_ids=[block.block_id for block in blocks],
        merge_reason=_merge_reason(triages),
        focus=[],
        language=languages[0] if len(languages) == 1 else ("mixed" if languages else ""),
        files=files,
        matched_rule_count=sum(item.matched_rule_count for item in triages),
        added_lines_count=sum(len(block.added_lines) for block in blocks),
    )


def _title(review_depth: str, files: Sequence[str], blocks: Sequence[ReviewBlock]) -> str:
    file_label = files[0] if len(files) == 1 else f"{len(files)} files"
    if len(blocks) == 1:
        block = blocks[0]
        scope = block.scope_name or block.scope_kind or "scope"
        return f"{review_depth} review for {scope} in {file_label}"
    return f"{review_depth} review for {len(blocks)} blocks in {file_label}"


def _merge_reason(triages: Sequence[_BlockTriage]) -> str:
    if len(triages) == 1:
        return triages[0].reason
    reasons = sorted({item.reason for item in triages})
    return f"grouped {len(triages)} blocks by file and existing scheduling class: " + "; ".join(reasons)


def _slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", value.lower()).strip("-")
    return slug[:48].strip("-") or "review"
