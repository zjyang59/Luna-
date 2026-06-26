import sys
import tempfile
import unittest
from datetime import datetime
import json
from pathlib import Path
from subprocess import run
from unittest.mock import patch


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

from models import (  # noqa: E402
    CommitMetadata,
    ContextQueryProtocol,
    EvidencePack,
    MatchedRule,
    ReviewBlock,
    ReviewBundle,
)
from reporting import (  # noqa: E402
    compute_rule_recall_stats,
    make_review_result_path,
    write_bundle_markdown,
    write_lazy_review_artifacts,
)
import write_review_result  # noqa: E402


def _rule(rule_id: str, match_tier: str) -> MatchedRule:
    return MatchedRule(
        rule_id=rule_id,
        title=rule_id,
        kind="deterministic",
        severity="high",
        category="business",
        score=1.0,
        confidence="medium",
        match_tier=match_tier,
    )


class ReportRendererTest(unittest.TestCase):
    def test_compute_rule_recall_stats_counts_occurrences_and_unique_rules(self):
        stats = compute_rule_recall_stats(
            {
                "block-a": [_rule("rule.primary", "primary"), _rule("rule.candidate", "candidate")],
                "block-b": [_rule("rule.primary", "primary")],
                "block-c": [],
            }
        )

        self.assertEqual(stats["total_effective_rule_occurrences"], 3)
        self.assertEqual(stats["primary_match_occurrences"], 2)
        self.assertEqual(stats["candidate_match_occurrences"], 1)
        self.assertEqual(stats["unique_effective_rules"], 2)
        self.assertEqual(stats["unique_primary_rules"], 1)
        self.assertEqual(stats["unique_candidate_rules"], 1)
        self.assertEqual(stats["blocks_with_effective_rules"], 2)

    def test_write_bundle_markdown_includes_rule_recall_stats(self):
        bundle = ReviewBundle(
            commit=CommitMetadata(
                commit_id="abc123",
                base_commit="base123",
                author="reviewer",
                subject="test commit",
            ),
            repo_path="/tmp/repo",
            snapshot_dir="/tmp/repo/.code-review/snapshots/abc123",
            config_path="<default>",
            files=[],
            review_blocks=[],
            ast_contexts={},
            rule_selection={},
            features={},
            matched_rules={
                "block-a": [_rule("rule.primary", "primary"), _rule("rule.candidate", "candidate")]
            },
            semantic_candidates=[],
            evidence_packs={},
            summary="summary text",
            rule_recall_stats={
                "total_effective_rule_occurrences": 2,
                "primary_match_occurrences": 1,
                "candidate_match_occurrences": 1,
                "unique_effective_rules": 2,
                "unique_primary_rules": 1,
                "unique_candidate_rules": 1,
                "blocks_with_effective_rules": 1,
            },
            context_query_protocol=ContextQueryProtocol(
                backend_options={
                    "rg_snapshot_search": {
                        "command_template": "sudo -n docker exec -w /workspace/snapshot ast-checker rg -n '<pattern>' ."
                    }
                }
            ),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "report.md"
            write_bundle_markdown(bundle, output)
            content = output.read_text(encoding="utf-8")

        self.assertIn("## 规则召回统计", content)
        self.assertIn("Review Mode: `dual_track_rg_guided`", content)
        self.assertIn("Context Query: primary `rg_snapshot_search`", content)
        self.assertIn("RG Command: `sudo -n docker exec", content)
        self.assertIn("Role Review Targets: `bug_behavior`", content)
        self.assertIn("有效规则出现次数: 2", content)
        self.assertIn("精准 match（primary）: 1 次 / 1 条去重规则", content)
        self.assertIn("候选 candidates: 1 次 / 1 条去重规则", content)

    def test_write_bundle_markdown_includes_timing_summary(self):
        bundle = ReviewBundle(
            commit=CommitMetadata(commit_id="abc123", base_commit="base123"),
            repo_path="/tmp/repo",
            snapshot_dir="/tmp/repo/.code-review/snapshots/abc123",
            config_path="<default>",
            files=[],
            review_blocks=[],
            ast_contexts={},
            rule_selection={},
            matched_rules={},
            semantic_candidates=[],
            evidence_packs={},
            summary="summary text",
            timings={
                "total_seconds": 1.734,
                "total_milliseconds": 1734,
                "stages": [
                    {
                        "name": "snapshot",
                        "seconds": 0.251,
                        "milliseconds": 251,
                        "status": "ok",
                    },
                    {
                        "name": "ast-grep",
                        "seconds": 1.002,
                        "milliseconds": 1002,
                        "status": "ok",
                    },
                ],
            },
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "report.md"
            write_bundle_markdown(bundle, output)
            content = output.read_text(encoding="utf-8")

        self.assertIn("## Timing", content)
        self.assertIn("Total: 1.734s", content)
        self.assertIn("snapshot: 0.251s", content)
        self.assertIn("ast-grep: 1.002s", content)

    def test_write_bundle_markdown_includes_added_snippet_and_rule_checks(self):
        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="demo",
            start_line=10,
            end_line=12,
            added_lines=[11],
            diff_text="   11 + risky();",
            snippet="   10   before();\n   11 + risky();\n   12   after();",
            added_only_snippet="   11 + risky();",
        )
        rule = _rule("rule.primary", "primary")
        rule.checks = ["检查新增调用是否有 fallback", "检查错误码是否透传"]
        rule.matched_signals = ["ast-grep:lines:11-11"]
        bundle = ReviewBundle(
            commit=CommitMetadata(commit_id="abc123", base_commit="base123"),
            repo_path="/tmp/repo",
            snapshot_dir="/tmp/repo/.code-review/snapshots/abc123",
            config_path="<default>",
            files=[],
            review_blocks=[block],
            ast_contexts={},
            rule_selection={},
            matched_rules={"src/demo.cpp#1": [rule]},
            semantic_candidates=[],
            evidence_packs={
                "src/demo.cpp#1": EvidencePack(
                    block_id="src/demo.cpp#1",
                    core_snippet=block.snippet,
                    scope_snippet=block.snippet,
                    added_only_snippet=block.added_only_snippet,
                    matched_rules=[rule],
                    ast_grep_matches=[
                        {
                            "rule_id": "rule.primary",
                            "file_path": "src/demo.cpp",
                            "start_line": 11,
                            "end_line": 11,
                            "snippet": "risky();",
                        }
                    ],
                )
            },
            summary="summary text",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "report.md"
            write_bundle_markdown(bundle, output)
            content = output.read_text(encoding="utf-8")

        self.assertIn("Added-only snippet", content)
        self.assertIn("11 + risky();", content)
        self.assertIn("Review entry: use this block as the starting point", content)
        self.assertIn("检查新增调用是否有 fallback", content)
        self.assertIn("ast-grep matches", content)
        self.assertIn("src/demo.cpp:11-11", content)

    def test_write_lazy_review_artifacts_outputs_index_and_block_packets(self):
        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="demo",
            start_line=10,
            end_line=12,
            added_lines=[11],
            diff_text="   11 + risky();",
            snippet="   10   before();\n   11 + risky();\n   12   after();",
            added_only_snippet="   11 + risky();",
            ast_summary={"added_calls": ["risky"]},
            symbols=["demo", "risky"],
        )
        rule = _rule("rule.primary", "primary")
        bundle = ReviewBundle(
            commit=CommitMetadata(commit_id="abc123def456", base_commit="base123"),
            repo_path="/tmp/repo",
            snapshot_dir="/tmp/repo/.code-review/snapshots/abc123def456",
            config_path="<default>",
            files=[],
            review_blocks=[block],
            ast_contexts={},
            rule_selection={},
            matched_rules={"src/demo.cpp#1": [rule]},
            semantic_candidates=[],
            evidence_packs={
                "src/demo.cpp#1": EvidencePack(
                    block_id="src/demo.cpp#1",
                    core_snippet=block.snippet,
                    scope_snippet=block.snippet,
                    added_only_snippet=block.added_only_snippet,
                    matched_rules=[rule],
                    usage="starter_only",
                    boundary="not_review_boundary",
                )
            },
            summary="summary text",
            review_source={
                "source_type": "gitlab_merge_request",
                "mode": "source-diff",
                "mr_url": "https://git/mr/1",
            },
            context_query_protocol=ContextQueryProtocol(
                backend_options={
                    "rg_snapshot_search": {
                        "execution": "local",
                        "snapshot_root": "/tmp/repo/.code-review/snapshots/abc123def456",
                        "command_template": "rg -n '<pattern>' .",
                    }
                }
            ),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            paths = write_lazy_review_artifacts(
                bundle,
                output_dir / "review_index_abc123def456.json",
                output_dir / "blocks" / "abc123def456",
            )
            index = json.loads(Path(paths["index_path"]).read_text(encoding="utf-8"))
            block_json_path = Path(index["blocks"][0]["json_path"])
            block_md_path = Path(index["blocks"][0]["markdown_path"])
            packet = json.loads(block_json_path.read_text(encoding="utf-8"))
            block_md = block_md_path.read_text(encoding="utf-8")

        self.assertEqual(index["schema_version"], "v3.lazy-review-index.1")
        self.assertEqual(index["loading_policy"]["first_read"], "review_index")
        self.assertEqual(index["review_source"]["source_type"], "gitlab_merge_request")
        self.assertEqual(index["blocks"][0]["block_id"], "src/demo.cpp#1")
        self.assertEqual(index["blocks"][0]["matched_rule_count"], 1)
        self.assertNotIn("small_snippet", json.dumps(index, ensure_ascii=False))
        self.assertEqual(packet["schema_version"], "v3.lazy-review-block.1")
        self.assertEqual(packet["review_source"]["mode"], "source-diff")
        self.assertEqual(packet["review_entry"]["added_calls"], ["risky"])
        self.assertEqual(packet["rule_review_targets"][0]["rule_id"], "rule.primary")
        self.assertEqual(packet["evidence_pack"]["usage"], "starter_only")
        self.assertEqual(packet["evidence_pack"]["boundary"], "not_review_boundary")
        self.assertEqual(packet["context_query_protocol"]["primary_backend"], "rg_snapshot_search")
        self.assertIn("Use this block packet as the review input", block_md)
        self.assertIn("rg -n '<pattern>' .", block_md)

    def test_make_review_result_path_uses_model_commit_and_minute_timestamp(self):
        path = make_review_result_path(
            repo_path=Path("/repo"),
            model_name="gpt/5.4",
            commit_id="abc123",
            timestamp=datetime(2026, 4, 15, 17, 5),
        )

        self.assertEqual(path, Path("/repo/.code-review/review_result/gpt-5.4-abc123-202604151705.md"))

    def test_write_review_result_script_writes_final_markdown_from_input_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir) / "repo"
            repo_path.mkdir()
            input_path = Path(tmpdir) / "findings.md"
            input_path.write_text("# Findings\n\nhello\n", encoding="utf-8")
            script_path = SCRIPT_DIR / "write_review_result.py"

            result = run(
                [
                    sys.executable,
                    str(script_path),
                    "--repo-path",
                    str(repo_path),
                    "--commit-id",
                    "abc123",
                    "--model-name",
                    "gpt-5.4",
                    "--input-file",
                    str(input_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertIn("Wrote", result.stdout)
            self.assertIn("# Findings\n\nhello\n", result.stdout)
            outputs = list((repo_path / ".code-review" / "review_result").glob("gpt-5.4-abc123-*.md"))
            self.assertEqual(len(outputs), 1)
            self.assertEqual(outputs[0].read_text(encoding="utf-8"), "# Findings\n\nhello\n")

    def test_write_review_result_script_injects_rule_recall_stats_from_analysis_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir) / "repo"
            repo_path.mkdir()
            analysis_dir = repo_path / ".code-review"
            analysis_dir.mkdir()
            (analysis_dir / "code_review_abc123def456.json").write_text(
                json.dumps(
                    {
                        "rule_recall_stats": {
                            "total_effective_rule_occurrences": 1134,
                            "primary_match_occurrences": 677,
                            "candidate_match_occurrences": 457,
                            "unique_effective_rules": 50,
                            "unique_primary_rules": 42,
                            "unique_candidate_rules": 14,
                            "blocks_with_effective_rules": 55,
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            input_path = Path(tmpdir) / "findings.md"
            input_path.write_text("# Findings\n\nhello\n", encoding="utf-8")
            script_path = SCRIPT_DIR / "write_review_result.py"

            run(
                [
                    sys.executable,
                    str(script_path),
                    "--repo-path",
                    str(repo_path),
                    "--commit-id",
                    "abc123def4567890",
                    "--model-name",
                    "gpt-5.4",
                    "--input-file",
                    str(input_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            outputs = list((repo_path / ".code-review" / "review_result").glob("gpt-5.4-abc123def4567890-*.md"))
            self.assertEqual(len(outputs), 1)
            content = outputs[0].read_text(encoding="utf-8")
            self.assertIn("## 规则召回统计", content)
            self.assertIn("有效规则出现次数: 1134", content)
            self.assertIn("精准 match（primary）: 677 次 / 42 条去重规则", content)
            self.assertIn("候选 candidates: 457 次 / 14 条去重规则", content)
            self.assertIn("去重有效规则数: 50", content)
            self.assertIn("命中有效规则的 review block 数: 55", content)

    def test_write_review_result_script_injects_ai_review_timing_from_start_marker(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir) / "repo"
            repo_path.mkdir()
            analysis_dir = repo_path / ".code-review"
            analysis_dir.mkdir()
            (analysis_dir / "ai_review_timing_abc123def456.json").write_text(
                json.dumps(
                    {
                        "commit_id": "abc123def4567890",
                        "model_name": "gpt-5.4",
                        "started_at": "1970-01-01T00:01:40+00:00",
                        "started_at_epoch_seconds": 100.0,
                        "status": "started",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            input_path = Path(tmpdir) / "findings.md"
            input_path.write_text("# Findings\n\nhello\n", encoding="utf-8")
            script_path = SCRIPT_DIR / "write_review_result.py"

            run(
                [
                    sys.executable,
                    str(script_path),
                    "--repo-path",
                    str(repo_path),
                    "--commit-id",
                    "abc123def4567890",
                    "--model-name",
                    "gpt-5.4",
                    "--input-file",
                    str(input_path),
                    "--ended-at-epoch",
                    "160.25",
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            outputs = list((repo_path / ".code-review" / "review_result").glob("gpt-5.4-abc123def4567890-*.md"))
            self.assertEqual(len(outputs), 1)
            content = outputs[0].read_text(encoding="utf-8")
            marker = json.loads(
                (analysis_dir / "ai_review_timing_abc123def456.json").read_text(
                    encoding="utf-8"
                )
            )

        self.assertIn("## AI Review Timing", content)
        self.assertIn("Elapsed: 60.250s", content)
        self.assertEqual(marker["status"], "completed")
        self.assertEqual(marker["elapsed_seconds"], 60.25)

    @patch("write_review_result._run_command")
    def test_write_review_result_cleans_session_docker_runner_artifacts(self, mock_run):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo_path = root / "repo"
            repo_path.mkdir()
            snapshot_dir = repo_path / ".code-review" / "snapshots" / "abc123def456"
            snapshot_dir.mkdir(parents=True)
            (snapshot_dir / "demo.cpp").write_text("void demo() {}\n", encoding="utf-8")
            effective_rules_dir = repo_path / ".code-review" / "effective-rules" / "abc123def456"
            effective_rules_root = effective_rules_dir / "rules"
            effective_rules_root.mkdir(parents=True)
            (effective_rules_root / "demo.yml").write_text(
                "id: demo\nrule:\n  pattern: demo()\n",
                encoding="utf-8",
            )
            ast_host_root = root / "data" / "alice" / "ast"
            ast_root = ast_host_root / "4321"
            host_staged = ast_root / "context-snapshots" / "demo"
            workspace = ast_root / "workspaces" / "demo"
            host_staged.mkdir(parents=True)
            workspace.mkdir(parents=True)
            analysis_dir = repo_path / ".code-review"
            (analysis_dir / "code_review_abc123def456.json").write_text(
                json.dumps(
                    {
                        "snapshot_dir": str(snapshot_dir),
                        "runner_info": {
                            "ast_grep_runner": "docker",
                            "ast_checker_container": "ast-checker-alice",
                            "ast_checker_container_auto": True,
                            "docker_ast_root": str(ast_root),
                            "docker_ast_host_root": str(ast_host_root),
                            "ast_grep_rules_root": str(effective_rules_root),
                        },
                        "context_query_protocol": {
                            "backend_options": {
                                "rg_snapshot_search": {
                                    "host_staged_snapshot_root": str(host_staged)
                                }
                            }
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            input_path = root / "findings.md"
            input_path.write_text("# Findings\n\nhello\n", encoding="utf-8")

            with patch.object(
                sys,
                "argv",
                [
                    "write_review_result.py",
                    "--repo-path",
                    str(repo_path),
                    "--commit-id",
                    "abc123def4567890",
                    "--model-name",
                    "gpt-5.4",
                    "--input-file",
                    str(input_path),
                ],
            ):
                write_review_result.main()

            mock_run.assert_not_called()
            self.assertFalse(snapshot_dir.exists())
            self.assertFalse(effective_rules_dir.exists())
            self.assertFalse(host_staged.exists())
            self.assertFalse(workspace.exists())
            self.assertFalse(ast_root.exists())
            self.assertTrue(ast_host_root.exists())

    @patch("write_review_result._run_command")
    def test_write_review_result_keeps_external_ast_grep_rules_root(self, mock_run):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo_path = root / "repo"
            repo_path.mkdir()
            external_rules_root = root / "external-rules" / "rules"
            external_rules_root.mkdir(parents=True)
            (external_rules_root / "demo.yml").write_text(
                "id: demo\nrule:\n  pattern: demo()\n",
                encoding="utf-8",
            )
            analysis_dir = repo_path / ".code-review"
            analysis_dir.mkdir()
            (analysis_dir / "code_review_abc123def456.json").write_text(
                json.dumps(
                    {
                        "runner_info": {
                            "ast_grep_rules_root": str(external_rules_root),
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            input_path = root / "findings.md"
            input_path.write_text("# Findings\n\nhello\n", encoding="utf-8")

            with patch.object(
                sys,
                "argv",
                [
                    "write_review_result.py",
                    "--repo-path",
                    str(repo_path),
                    "--commit-id",
                    "abc123def4567890",
                    "--model-name",
                    "gpt-5.4",
                    "--input-file",
                    str(input_path),
                ],
            ):
                write_review_result.main()

            mock_run.assert_not_called()
            self.assertTrue(external_rules_root.exists())

    @patch("write_review_result._run_command")
    def test_write_review_result_keeps_other_effective_rules_commit_dir(self, mock_run):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo_path = root / "repo"
            repo_path.mkdir()
            other_effective_rules_dir = repo_path / ".code-review" / "effective-rules" / "othercommit"
            other_effective_rules_root = other_effective_rules_dir / "rules"
            other_effective_rules_root.mkdir(parents=True)
            (other_effective_rules_root / "demo.yml").write_text(
                "id: demo\nrule:\n  pattern: demo()\n",
                encoding="utf-8",
            )
            analysis_dir = repo_path / ".code-review"
            (analysis_dir / "code_review_abc123def456.json").write_text(
                json.dumps(
                    {
                        "runner_info": {
                            "ast_grep_rules_root": str(other_effective_rules_root),
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            input_path = root / "findings.md"
            input_path.write_text("# Findings\n\nhello\n", encoding="utf-8")

            with patch.object(
                sys,
                "argv",
                [
                    "write_review_result.py",
                    "--repo-path",
                    str(repo_path),
                    "--commit-id",
                    "abc123def4567890",
                    "--model-name",
                    "gpt-5.4",
                    "--input-file",
                    str(input_path),
                ],
            ):
                write_review_result.main()

            mock_run.assert_not_called()
            self.assertTrue(other_effective_rules_dir.exists())

    @patch("write_review_result._run_command")
    def test_write_review_result_keeps_explicit_shared_docker_container(self, mock_run):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo_path = root / "repo"
            repo_path.mkdir()
            snapshot_dir = repo_path / ".code-review" / "snapshots" / "abc123def456"
            snapshot_dir.mkdir(parents=True)
            ast_root = root / "ast-root"
            ast_root.mkdir()
            analysis_dir = repo_path / ".code-review"
            (analysis_dir / "code_review_abc123def456.json").write_text(
                json.dumps(
                    {
                        "snapshot_dir": str(snapshot_dir),
                        "runner_info": {
                            "ast_grep_runner": "docker",
                            "ast_checker_container": "shared-ast-checker",
                            "ast_checker_container_auto": False,
                            "docker_ast_root": str(ast_root),
                            "docker_ast_host_root": str(ast_root.parent),
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            input_path = root / "findings.md"
            input_path.write_text("# Findings\n\nhello\n", encoding="utf-8")

            with patch.object(
                sys,
                "argv",
                [
                    "write_review_result.py",
                    "--repo-path",
                    str(repo_path),
                    "--commit-id",
                    "abc123def4567890",
                    "--model-name",
                    "gpt-5.4",
                    "--input-file",
                    str(input_path),
                ],
            ):
                write_review_result.main()

            mock_run.assert_not_called()
            self.assertFalse(snapshot_dir.exists())
            self.assertTrue(ast_root.exists())

    def test_write_review_result_script_filters_findings_outside_added_lines(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir) / "repo"
            repo_path.mkdir()
            analysis_dir = repo_path / ".code-review"
            analysis_dir.mkdir()
            (analysis_dir / "code_review_abc123def456.json").write_text(
                json.dumps(
                    {
                        "review_blocks": [
                            {
                                "file_path": "src/demo.cpp",
                                "added_lines": [11, 12],
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            input_path = Path(tmpdir) / "findings.md"
            input_path.write_text(
                "\n".join(
                    [
                        "# Findings",
                        "",
                        "### High",
                        "",
                        "#### [高] 历史代码问题",
                        "- **违反位置**: `src/demo.cpp:20-21`",
                        "- **问题分析**: old lines only",
                        "",
                        "#### [高] 新增代码问题",
                        "- **违反位置**: `src/demo.cpp:11-13`",
                        "- **问题分析**: hits added lines",
                        "",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            script_path = SCRIPT_DIR / "write_review_result.py"

            result = run(
                [
                    sys.executable,
                    str(script_path),
                    "--repo-path",
                    str(repo_path),
                    "--commit-id",
                    "abc123def4567890",
                    "--model-name",
                    "gpt-5.4",
                    "--input-file",
                    str(input_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            self.assertIn("Filtered findings by added_lines validation", result.stdout)
            outputs = list((repo_path / ".code-review" / "review_result").glob("gpt-5.4-abc123def4567890-*.md"))
            self.assertEqual(len(outputs), 1)
            content = outputs[0].read_text(encoding="utf-8")
            self.assertNotIn("历史代码问题", content)
            self.assertIn("新增代码问题", content)
            self.assertIn("## Findings Added-Lines 校验", content)
            self.assertIn("violation locations do not hit added lines: 1", content)


if __name__ == "__main__":
    unittest.main()
