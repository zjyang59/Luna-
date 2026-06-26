import sys
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

from rule_recall import AstGrepHit  # noqa: E402
from models import DiffFile, MatchedRule, ReviewBlock  # noqa: E402
from review_commit import build_starter_evidence_pack  # noqa: E402


class StarterEvidenceTest(unittest.TestCase):
    def test_starter_evidence_includes_ast_grep_match_snippets_for_block_rules(self):
        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="demo",
            start_line=1,
            end_line=3,
            added_lines=[2],
            diff_text="",
            snippet="    1   before();\n    2 + risky();\n    3   after();",
            added_only_snippet="    2 + risky();",
        )
        diff_file = DiffFile(
            old_path="src/demo.cpp",
            file_path="src/demo.cpp",
            change_type="M",
            language="cpp",
            patch="",
            content="before();\nrisky();\nafter();\n",
            added_lines=[2],
        )
        rule = MatchedRule(
            rule_id="rule.risky",
            title="risky",
            kind="pattern_context",
            severity="high",
            category="base",
            score=11,
            confidence="high",
        )
        hit = AstGrepHit(
            rule_id="rule.risky",
            file_path="src/demo.cpp",
            start_line=2,
            end_line=2,
            lines=[2],
            message="risky call",
            severity="warning",
        )

        evidence = build_starter_evidence_pack(
            block,
            diff_file,
            [rule],
            [hit],
        )

        self.assertEqual(len(evidence.ast_grep_matches), 1)
        self.assertEqual(evidence.ast_grep_matches[0]["rule_id"], "rule.risky")
        self.assertEqual(evidence.ast_grep_matches[0]["start_line"], 2)
        self.assertIn("risky();", evidence.ast_grep_matches[0]["snippet"])
        self.assertEqual(evidence.usage, "starter_only")
        self.assertEqual(evidence.boundary, "not_review_boundary")

    def test_starter_evidence_does_not_pull_candidate_callee_context(self):
        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="demo",
            start_line=1,
            end_line=3,
            added_lines=[2],
            diff_text="",
            snippet="    2 + callCallee();",
            added_only_snippet="    2 + callCallee();",
        )
        diff_file = DiffFile(
            old_path="src/demo.cpp",
            file_path="src/demo.cpp",
            change_type="M",
            language="cpp",
            patch="",
            content="void demo() {\n  callCallee();\n}\n",
            added_lines=[2],
        )
        rule = MatchedRule(
            rule_id="rule.callee",
            title="callee",
            kind="pattern_context",
            severity="high",
            category="base",
            score=7,
            confidence="medium",
            match_tier="candidate",
            matched_signals=[
                "ast-grep:callee-file:src/callee.cpp",
                "ast-grep:callee-lines:8-8",
            ],
        )
        hit = AstGrepHit(
            rule_id="rule.callee",
            file_path="src/callee.cpp",
            start_line=8,
            end_line=8,
            lines=[8],
            message="callee risk",
            severity="warning",
        )

        evidence = build_starter_evidence_pack(
            block,
            diff_file,
            [rule],
            [hit],
        )

        self.assertEqual(evidence.ast_grep_matches, [])

    def test_starter_evidence_does_not_use_rule_required_context(self):
        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="demo",
            start_line=1,
            end_line=5,
            added_lines=[3],
            diff_text="",
            snippet="    1   void demo() {\n    2     if (ok) {\n    3 +     risky();\n    4     }\n    5   }",
            added_only_snippet="    3 + risky();",
            symbols=["risky"],
        )
        diff_file = DiffFile(
            old_path="src/demo.cpp",
            file_path="src/demo.cpp",
            change_type="M",
            language="cpp",
            patch="",
            content="void demo() {\n  if (ok) {\n    risky();\n  }\n}\n",
            added_lines=[3],
        )
        rule = MatchedRule(
            rule_id="rule.risky",
            title="risky",
            kind="pattern_context",
            severity="high",
            category="base",
            score=11,
            confidence="high",
        )

        evidence = build_starter_evidence_pack(
            block,
            diff_file,
            [rule],
            [],
        )

        self.assertEqual(evidence.related_definitions, [])
        self.assertFalse(hasattr(evidence, "control_flow_notes"))


if __name__ == "__main__":
    unittest.main()
