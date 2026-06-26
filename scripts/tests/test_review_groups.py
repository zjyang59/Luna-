import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

from models import CommitMetadata, MatchedRule, ReviewBlock, ReviewBundle  # noqa: E402
from reporting import write_lazy_review_artifacts  # noqa: E402
from review_groups import build_review_groups, compute_review_group_coverage  # noqa: E402


def _block(
    block_id: str,
    file_path: str,
    scope_name: str,
    added_lines,
    added_only_snippet: str,
    language: str = "cpp",
    scope_kind: str = "function",
    ast_summary=None,
) -> ReviewBlock:
    return ReviewBlock(
        block_id=block_id,
        file_path=file_path,
        language=language,
        scope_kind=scope_kind,
        scope_name=scope_name,
        start_line=min(added_lines) if added_lines else 1,
        end_line=max(added_lines) if added_lines else 1,
        added_lines=list(added_lines),
        diff_text=added_only_snippet,
        snippet=added_only_snippet,
        added_only_snippet=added_only_snippet,
        ast_summary=ast_summary or {},
    )


def _rule(rule_id: str, severity: str = "high") -> MatchedRule:
    return MatchedRule(
        rule_id=rule_id,
        title=rule_id,
        kind="deterministic",
        severity=severity,
        category="business",
        score=1.0,
        confidence="medium",
    )


class ReviewGroupsTest(unittest.TestCase):
    def test_build_review_groups_uses_existing_signals_without_text_risk_hardcoding(self):
        blocks = [
            _block(
                "src/demo.cpp#rule-hit",
                "src/demo.cpp",
                "Login",
                [20, 21],
                "+ auto rsp = client.Call(req);\n+ cache.Set(uid, rsp);",
                ast_summary={"added_calls": ["client.Call", "cache.Set"]},
            ),
            _block(
                "src/demo.cpp#plain-call",
                "src/demo.cpp",
                "Update",
                [40],
                "+ auto rsp = client.Call(req);",
                ast_summary={"added_calls": ["client.Call"]},
            ),
            _block(
                "src/demo.cpp#plain-state",
                "src/demo.cpp",
                "Update",
                [41],
                "+ status = rsp.status();",
            ),
            _block(
                "docs/readme.md#empty",
                "docs/readme.md",
                "<top-level>",
                [],
                "",
                language="markdown",
                scope_kind="top_level",
            ),
        ]

        groups = build_review_groups(
            blocks,
            matched_rules={"src/demo.cpp#rule-hit": [_rule("rpc.timeout")]},
        )
        coverage = compute_review_group_coverage(blocks, groups)

        self.assertEqual(coverage["total_blocks"], 4)
        self.assertEqual(coverage["covered_blocks"], 4)
        self.assertEqual(coverage["missing_blocks"], [])
        self.assertEqual(coverage["duplicate_blocks"], [])

        groups_by_depth = {}
        for group in groups:
            groups_by_depth.setdefault(group.review_depth, []).append(group)

        self.assertEqual(groups_by_depth["full"][0].block_ids, ["src/demo.cpp#rule-hit"])
        self.assertEqual(groups_by_depth["full"][0].priority, "P0")
        self.assertEqual(groups_by_depth["full"][0].matched_rule_count, 1)
        self.assertEqual(groups_by_depth["standard"][0].block_ids, ["src/demo.cpp#plain-call", "src/demo.cpp#plain-state"])
        self.assertEqual(groups_by_depth["standard"][0].priority, "P2")
        self.assertEqual(groups_by_depth["skip"][0].block_ids, ["docs/readme.md#empty"])
        self.assertEqual(groups_by_depth["skip"][0].priority, "P3")

    def test_lazy_artifacts_include_review_groups_and_block_group_reference(self):
        risky = _block(
            "src/demo.cpp#login",
            "src/demo.cpp",
            "Login",
            [20],
            "+ auto rsp = client.Call(req);",
            ast_summary={"added_calls": ["client.Call"]},
        )
        include = _block(
            "src/demo.cpp#plain",
            "src/demo.cpp",
            "Update",
            [40],
            "+ next = value;",
        )
        groups = build_review_groups(
            [risky, include],
            matched_rules={"src/demo.cpp#login": [_rule("rpc.timeout")]},
        )
        bundle = ReviewBundle(
            commit=CommitMetadata(commit_id="abc123def456", base_commit="base123"),
            repo_path="/tmp/repo",
            snapshot_dir="/tmp/repo/.code-review/snapshots/abc123def456",
            config_path="<default>",
            files=[],
            review_blocks=[risky, include],
            ast_contexts={},
            rule_selection={},
            matched_rules={"src/demo.cpp#login": [_rule("rpc.timeout")]},
            semantic_candidates=[],
            evidence_packs={},
            summary="summary text",
            review_groups=groups,
            review_group_coverage=compute_review_group_coverage([risky, include], groups),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            paths = write_lazy_review_artifacts(
                bundle,
                root / "review_index_abc123def456.json",
                root / "blocks" / "abc123def456",
            )
            index = json.loads(Path(paths["index_path"]).read_text(encoding="utf-8"))
            first_packet = json.loads(
                Path(index["blocks"][0]["json_path"]).read_text(encoding="utf-8")
            )

        self.assertIn("review_groups", index)
        self.assertIn("review_group_coverage", index)
        self.assertEqual(index["review_group_coverage"]["covered_blocks"], 2)
        self.assertEqual(index["loading_policy"]["then_read"], "review_groups[].block_packet_paths for the group being reviewed")
        self.assertEqual(index["review_groups"][0]["review_depth"], "full")
        self.assertEqual(index["blocks"][0]["review_group_id"], index["review_groups"][0]["group_id"])
        self.assertEqual(first_packet["review_group"]["group_id"], index["review_groups"][0]["group_id"])
        self.assertEqual(first_packet["review_group"]["review_depth"], "full")


if __name__ == "__main__":
    unittest.main()
