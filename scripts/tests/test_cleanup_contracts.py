import dataclasses
import importlib
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

from rule_recall import (  # noqa: E402
    AstGrepRuleMeta,
    filter_ast_grep_rule_catalog,
    load_ast_grep_rule_catalog,
)
from rule_recall import AstGrepHit  # noqa: E402
from models import (  # noqa: E402
    CommitMetadata,
    ContextQueryProtocol,
    DiffFile,
    EvidencePack,
    ReviewAnchor,
    ReviewBlock,
    ReviewBundle,
    ReviewContext,
    ReviewEntry,
    ReviewPlan,
    ReviewRoleTarget,
)
from reporting import write_bundle_json  # noqa: E402
from rule_recall import build_recalled_rules  # noqa: E402
from config import create_default_review_config, load_review_config, resolve_rule_selection  # noqa: E402


class CleanupContractsTest(unittest.TestCase):
    def test_language_registry_drives_code_file_and_language_detection(self):
        diff_blocks = importlib.import_module("diff_blocks")

        self.assertTrue(diff_blocks.is_code_file("src/RewardService.java"))
        self.assertEqual(diff_blocks.detect_language("src/RewardService.java"), "java")
        self.assertTrue(diff_blocks.is_code_file("web/app.tsx"))
        self.assertEqual(diff_blocks.detect_language("web/app.tsx"), "typescript")
        self.assertEqual(diff_blocks.detect_language("CMakeLists.txt"), "cmake")
        self.assertFalse(diff_blocks.is_code_file("README.md"))

    def test_java_adapter_enriches_review_block_semantics_and_query_hints(self):
        diff_blocks = importlib.import_module("diff_blocks")
        content = "\n".join(
            [
                "import org.springframework.scheduling.annotation.Async;",
                "class RewardService {",
                "  @Async(\"rewardExecutor\")",
                "  @Transactional",
                "  public void sendReward(Future<String> future) throws Exception {",
                "    future.get();",
                "  }",
                "}",
            ]
        )
        diff_file = DiffFile(
            old_path="src/RewardService.java",
            file_path="src/RewardService.java",
            change_type="M",
            language="java",
            patch="",
            content=content,
            added_lines=[6],
        )

        blocks, ast_contexts, warnings = diff_blocks.build_review_blocks([diff_file])

        self.assertEqual(warnings, [])
        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block.scope_kind, "method")
        self.assertEqual(block.scope_name, "sendReward")
        self.assertEqual(block.ast_summary["adapter"], "java")
        self.assertEqual(block.ast_summary["qualified_scope_name"], "RewardService.sendReward")
        self.assertEqual(block.ast_summary["annotations"], ['@Async("rewardExecutor")', "@Transactional"])
        self.assertIn("async_entry", block.ast_summary["semantic_markers"])
        self.assertIn("transaction_boundary", block.ast_summary["semantic_markers"])
        self.assertEqual(block.ast_summary["added_calls"], ["future.get"])
        self.assertEqual(ast_contexts["src/RewardService.java"].parser_backend, "tree-sitter:java")

        entry = ReviewEntry.from_block(block)

        self.assertEqual(entry.context_query_hints["qualified_scope_name"], "RewardService.sendReward")
        self.assertIn("sendReward\\(", entry.context_query_hints["rg_queries"])
        self.assertIn("rewardExecutor", entry.context_query_hints["config_queries"])
        self.assertIn("future.get", entry.context_query_hints["callee_queries"])

    def test_review_block_schema_excludes_legacy_path_tags(self):
        field_names = {field.name for field in dataclasses.fields(ReviewBlock)}
        self.assertNotIn("path_tags", field_names)
        self.assertNotIn("line_count", field_names)
        self.assertNotIn("parallel_review", field_names)

        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="Process",
            start_line=1,
            end_line=3,
            added_lines=[2],
            diff_text="    2 + call();",
            snippet="    2 + call();",
        )

        self.assertNotIn("path_tags", block.to_dict())

    def test_review_block_splits_anchor_context_and_plan(self):
        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="Process",
            start_line=1,
            end_line=5,
            added_lines=[3],
            diff_text="    3 + call();",
            snippet="    1   void Process() {}\n    3 + call();",
            added_only_snippet="    3 + call();",
            ast_summary={
                "calls": ["call"],
                "added_calls": ["call"],
                "enclosing_class": "Worker",
            },
            symbols=["Process", "call"],
        )

        anchor = ReviewAnchor.from_block(block)
        context = ReviewContext.from_block(block)
        plan = ReviewPlan.from_block(block, parallel_review_threshold=4)

        self.assertEqual(anchor.added_calls, ["call"])
        self.assertEqual(context.calls, ["call"])
        self.assertEqual(context.enclosing_class, "Worker")
        self.assertTrue(plan.parallel_review)

    def test_review_entry_is_minimal_entry_point_with_context_hints(self):
        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="Process",
            start_line=10,
            end_line=20,
            added_lines=[15],
            diff_text="   15 + call();",
            snippet="   15 + call();",
            added_only_snippet="   15 + call();",
            ast_summary={
                "added_calls": ["call"],
                "enclosing_class": "Worker",
            },
            symbols=["Process", "call"],
        )

        entry = ReviewEntry.from_block(block)

        self.assertEqual(entry.added_calls, ["call"])
        self.assertEqual(entry.context_query_hints["changed_function"], "Process")
        self.assertEqual(entry.context_query_hints["enclosing_class"], "Worker")
        self.assertEqual(entry.context_query_hints["preferred_backend"], "rg_snapshot_search")
        self.assertTrue(entry.context_query_hints["preferred_snapshot"])
        self.assertFalse(hasattr(entry, "graph_query_hints"))

    def test_evidence_pack_is_explicitly_starter_context_not_boundary(self):
        evidence = EvidencePack(
            block_id="src/demo.cpp#1",
            core_snippet="   15 + call();",
            scope_snippet="   15 + call();",
        )

        self.assertEqual(evidence.usage, "starter_only")
        self.assertEqual(evidence.boundary, "not_review_boundary")

    def test_bundle_json_emits_analysis_context_and_keeps_features_alias(self):
        block = ReviewBlock(
            block_id="src/demo.cpp#1",
            file_path="src/demo.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="Process",
            start_line=1,
            end_line=3,
            added_lines=[2],
            diff_text="    2 + call();",
            snippet="    2 + call();",
        )
        bundle = ReviewBundle(
            commit=CommitMetadata(commit_id="abc123", base_commit="base123"),
            repo_path="/tmp/repo",
            snapshot_dir="/tmp/repo/.code-review/snapshots/abc123",
            config_path="<default>",
            files=[],
            review_blocks=[block],
            ast_contexts={},
            rule_selection={},
            analysis_context={"block#1": {"recall_backend": "ast-grep"}},
            matched_rules={},
            semantic_candidates=[],
            evidence_packs={},
            summary="summary",
            review_source={
                "source_type": "gitlab_merge_request",
                "mode": "source-diff",
                "mr_url": "https://git/mr/1",
            },
        )

        data = bundle.to_dict()

        self.assertEqual(data["analysis_context"], {"block#1": {"recall_backend": "ast-grep"}})
        self.assertEqual(data["features"], data["analysis_context"])
        self.assertEqual(data["review_mode"], "dual_track_rg_guided")
        self.assertIn("review_entries", data)
        self.assertIn("context_query_protocol", data)
        self.assertIn("role_review_targets", data)
        self.assertEqual(data["review_anchors"][0]["block_id"], "src/demo.cpp#1")
        self.assertEqual(data["review_contexts"]["src/demo.cpp#1"]["snippet"], "    2 + call();")
        self.assertIn("parallel_review", data["review_plan"]["src/demo.cpp#1"])
        self.assertEqual(data["review_source"]["source_type"], "gitlab_merge_request")
        self.assertEqual(data["review_source"]["mode"], "source-diff")

    def test_bundle_accepts_explicit_v3_protocol_and_roles(self):
        bundle = ReviewBundle(
            commit=CommitMetadata(commit_id="abc123", base_commit="base123"),
            repo_path="/tmp/repo",
            snapshot_dir="/tmp/repo/.code-review/snapshots/abc123",
            config_path="<default>",
            files=[],
            review_blocks=[],
            ast_contexts={},
            rule_selection={},
            analysis_context={},
            matched_rules={},
            semantic_candidates=[],
            evidence_packs={},
            summary="summary",
            role_review_targets=[
                ReviewRoleTarget(
                    role_id="architecture",
                    title="Architecture reviewer",
                    objective="Check architectural boundary risk.",
                )
            ],
            context_query_protocol=ContextQueryProtocol(query_budget_per_block=12),
        )

        data = bundle.to_dict()

        self.assertEqual(data["role_review_targets"][0]["role_id"], "architecture")
        self.assertEqual(data["context_query_protocol"]["primary_backend"], "rg_snapshot_search")
        self.assertEqual(data["context_query_protocol"]["query_budget_per_block"], 12)

    def test_review_commit_does_not_load_business_context_or_semantic_specs(self):
        review_commit = importlib.import_module("review_commit")

        self.assertFalse(hasattr(review_commit, "load_spec_context_for_selection"))
        self.assertFalse(hasattr(review_commit, "analyze_param_semantics"))
        self.assertFalse(hasattr(review_commit, "build_contracts_from_ast"))

    def test_review_config_ignores_business_context_and_spec_roots(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir)
            config_path = repo_path / "review_config.yaml"
            config_path.write_text(
                "\n".join(
                    [
                        "general_spec_root: /missing/general",
                        "business_spec_root: /missing/business",
                        "base_rules: [cache]",
                        "business_domains: [gift_send]",
                        "business_spec_files: [gift.md]",
                        "max_rules_per_block: 7",
                        "parallel_review_threshold: 99",
                        "path_rules:",
                        "  - name: service override",
                        "    paths: ['src/*']",
                        "    base_rules: [db-query]",
                        "    business_domains: [room]",
                        "    business_spec_files: [room.md]",
                        "    max_rules_per_block: 3",
                    ]
                ),
                encoding="utf-8",
            )

            config = load_review_config(repo_path, str(config_path))
            selection = resolve_rule_selection(config, "src/demo.cpp", "block#1")

        self.assertEqual(config.max_rules_per_block, 7)
        self.assertEqual(config.parallel_review_threshold, 99)
        self.assertEqual(selection.max_rules_per_block, 3)
        self.assertFalse(hasattr(selection, "base_rule_names"))
        self.assertFalse(hasattr(selection, "business_domains"))
        self.assertFalse(hasattr(selection, "business_rule_files"))

    def test_default_review_config_enables_only_base_ast_grep_rules(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = create_default_review_config(Path(tmpdir))
        catalog = {
            "base.move": AstGrepRuleMeta(
                rule_id="base.move",
                category="base",
                domain="cpp",
                subdomain="move_semantics",
                metadata={"relative_rule_path": "base/move.yml"},
            ),
            "business.gray": AstGrepRuleMeta(
                rule_id="business.gray",
                category="business",
                domain="release_control",
                subdomain="gray_release",
                metadata={"relative_rule_path": "business/gray.yml"},
            ),
        }

        filtered = filter_ast_grep_rule_catalog(catalog, [config])

        self.assertEqual(set(filtered), {"base.move"})

    def test_review_config_enables_business_ast_grep_rules_by_domain_and_subdomain(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir)
            config_path = repo_path / "review_config.yaml"
            config_path.write_text(
                "\n".join(
                    [
                        "business_domains:",
                        "  - domain: release_control",
                        "    subdomains: [gray_release]",
                    ]
                ),
                encoding="utf-8",
            )
            config = load_review_config(repo_path, str(config_path))
        catalog = {
            "base.move": AstGrepRuleMeta(
                rule_id="base.move",
                category="base",
                domain="cpp",
                subdomain="move_semantics",
                metadata={"relative_rule_path": "base/move.yml"},
            ),
            "business.gray": AstGrepRuleMeta(
                rule_id="business.gray",
                category="business",
                domain="release_control",
                subdomain="gray_release",
                metadata={"relative_rule_path": "business/gray.yml"},
            ),
            "business.room": AstGrepRuleMeta(
                rule_id="business.room",
                category="business",
                domain="room",
                subdomain="list",
                metadata={"relative_rule_path": "business/room.yml"},
            ),
        }

        filtered = filter_ast_grep_rule_catalog(catalog, [config])

        self.assertEqual(set(filtered), {"base.move", "business.gray"})

    def test_ast_grep_rule_loader_derives_language_and_business_domain_from_nested_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rules_root = Path(tmpdir)
            base_rule_path = rules_root / "base" / "java" / "blocking_wait.yml"
            base_rule_path.parent.mkdir(parents=True)
            base_rule_path.write_text(
                "\n".join(
                    [
                        "id: java.concurrency.blocking_wait",
                        "language: Java",
                        "rule:",
                        "  pattern: $F.get()",
                        "message: blocking wait",
                        "metadata:",
                        "  category: base",
                    ]
                ),
                encoding="utf-8",
            )
            business_rule_path = rules_root / "business" / "gift" / "send_guard.yml"
            business_rule_path.parent.mkdir(parents=True)
            business_rule_path.write_text(
                "\n".join(
                    [
                        "id: business.gift.send_guard",
                        "language: Cpp",
                        "rule:",
                        "  pattern: SendGift($$$ARGS)",
                        "message: gift send guard",
                        "metadata:",
                        "  category: business",
                        "  subdomain: send",
                    ]
                ),
                encoding="utf-8",
            )

            catalog = load_ast_grep_rule_catalog(str(rules_root))

        self.assertEqual(catalog["java.concurrency.blocking_wait"].language, "java")
        self.assertEqual(catalog["business.gift.send_guard"].language, "cpp")
        self.assertEqual(catalog["business.gift.send_guard"].domain, "gift")
        self.assertEqual(
            catalog["business.gift.send_guard"].metadata["relative_rule_path"],
            "business/gift/send_guard.yml",
        )

    def test_ast_grep_rule_loader_derives_business_language_domain_from_nested_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rules_root = Path(tmpdir)
            business_rule_path = rules_root / "business" / "cpp" / "gift" / "send_guard.yml"
            business_rule_path.parent.mkdir(parents=True)
            business_rule_path.write_text(
                "\n".join(
                    [
                        "id: business.gift.send_guard",
                        "rule:",
                        "  pattern: SendGift($$$ARGS)",
                        "message: gift send guard",
                        "metadata:",
                        "  category: business",
                    ]
                ),
                encoding="utf-8",
            )

            catalog = load_ast_grep_rule_catalog(str(rules_root))

        self.assertEqual(catalog["business.gift.send_guard"].language, "cpp")
        self.assertEqual(catalog["business.gift.send_guard"].domain, "gift")
        self.assertEqual(
            catalog["business.gift.send_guard"].metadata["relative_rule_path"],
            "business/cpp/gift/send_guard.yml",
        )

    def test_ast_grep_rule_loader_derives_business_subdomain_from_nested_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rules_root = Path(tmpdir)
            business_rule_path = rules_root / "business" / "java" / "gift" / "reward" / "result_check.yml"
            business_rule_path.parent.mkdir(parents=True)
            business_rule_path.write_text(
                "\n".join(
                    [
                        "id: java.gift.reward_result_check",
                        "rule:",
                        "  pattern: $S.dispatchReward($REQ)",
                        "message: reward result must be checked",
                        "metadata:",
                        "  category: business",
                    ]
                ),
                encoding="utf-8",
            )

            catalog = load_ast_grep_rule_catalog(str(rules_root))

        self.assertEqual(catalog["java.gift.reward_result_check"].language, "java")
        self.assertEqual(catalog["java.gift.reward_result_check"].domain, "gift")
        self.assertEqual(catalog["java.gift.reward_result_check"].subdomain, "reward")
        self.assertEqual(
            catalog["java.gift.reward_result_check"].metadata["relative_rule_path"],
            "business/java/gift/reward/result_check.yml",
        )

    def test_ast_grep_rule_loader_preserves_legacy_business_domain_subdirectories(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rules_root = Path(tmpdir)
            business_rule_path = rules_root / "business" / "gift" / "send" / "guard.yml"
            business_rule_path.parent.mkdir(parents=True)
            business_rule_path.write_text(
                "\n".join(
                    [
                        "id: business.gift.send_guard",
                        "language: Cpp",
                        "rule:",
                        "  pattern: SendGift($$$ARGS)",
                        "message: gift send guard",
                        "metadata:",
                        "  category: business",
                    ]
                ),
                encoding="utf-8",
            )

            catalog = load_ast_grep_rule_catalog(str(rules_root))

        self.assertEqual(catalog["business.gift.send_guard"].language, "cpp")
        self.assertEqual(catalog["business.gift.send_guard"].domain, "gift")
        self.assertEqual(catalog["business.gift.send_guard"].subdomain, "send")

    def test_ast_grep_rule_filter_keeps_base_rules_for_matching_languages(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = create_default_review_config(Path(tmpdir))
        catalog = {
            "base.cpp": AstGrepRuleMeta(
                rule_id="base.cpp",
                category="base",
                language="cpp",
                metadata={"relative_rule_path": "base/cpp/move.yml"},
            ),
            "base.java": AstGrepRuleMeta(
                rule_id="base.java",
                category="base",
                language="java",
                metadata={"relative_rule_path": "base/java/blocking.yml"},
            ),
            "base.legacy": AstGrepRuleMeta(
                rule_id="base.legacy",
                category="base",
                metadata={"relative_rule_path": "base/legacy.yml"},
            ),
            "business.gift": AstGrepRuleMeta(
                rule_id="business.gift",
                category="business",
                language="cpp",
                domain="gift",
                metadata={"relative_rule_path": "business/gift/send.yml"},
            ),
        }

        filtered = filter_ast_grep_rule_catalog(catalog, [config], languages=["cpp"])

        self.assertEqual(set(filtered), {"base.cpp", "base.legacy"})

    def test_ast_grep_rule_filter_applies_language_to_business_domain_rules(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir)
            config_path = repo_path / "review_config.yaml"
            config_path.write_text("business_domains: [gift]\n", encoding="utf-8")
            config = load_review_config(repo_path, str(config_path))
        catalog = {
            "base.cpp": AstGrepRuleMeta(
                rule_id="base.cpp",
                category="base",
                language="cpp",
                metadata={"relative_rule_path": "base/cpp/move.yml"},
            ),
            "business.gift.cpp": AstGrepRuleMeta(
                rule_id="business.gift.cpp",
                category="business",
                language="cpp",
                domain="gift",
                metadata={"relative_rule_path": "business/gift/send_cpp.yml"},
            ),
            "business.gift.java": AstGrepRuleMeta(
                rule_id="business.gift.java",
                category="business",
                language="java",
                domain="gift",
                metadata={"relative_rule_path": "business/gift/send_java.yml"},
            ),
            "business.room.cpp": AstGrepRuleMeta(
                rule_id="business.room.cpp",
                category="business",
                language="cpp",
                domain="room",
                metadata={"relative_rule_path": "business/room/list.yml"},
            ),
        }

        filtered = filter_ast_grep_rule_catalog(catalog, [config], languages=["cpp"])

        self.assertEqual(set(filtered), {"base.cpp", "business.gift.cpp"})

    def test_review_config_business_domains_select_language_specific_nested_rules(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            repo_path = tmp_path / "repo"
            repo_path.mkdir()
            config_path = repo_path / "review_config.yaml"
            config_path.write_text(
                "\n".join(
                    [
                        "business_domains:",
                        "  - domain: gift",
                        "    subdomains:",
                        "      - reward",
                        "      - idempotency",
                        "      - pool",
                        "  - domain: activity",
                        "    subdomains:",
                        "      - failure_compensation",
                    ]
                ),
                encoding="utf-8",
            )
            rules_root = tmp_path / "rules"
            for rule_path, rule_id in [
                ("base/java/logging.yml", "java.base.logging"),
                ("base/cpp/logging.yml", "cpp.base.logging"),
                ("business/java/gift/reward/result.yml", "java.gift.reward"),
                ("business/java/gift/idempotency/consume.yml", "java.gift.idempotency"),
                ("business/java/gift/pool/deduct.yml", "java.gift.pool"),
                ("business/java/gift/other/skip.yml", "java.gift.other"),
                ("business/java/activity/failure_compensation/retry.yml", "java.activity.failure_compensation"),
                ("business/cpp/gift/reward/result.yml", "cpp.gift.reward"),
            ]:
                path = rules_root / rule_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    "\n".join(
                        [
                            f"id: {rule_id}",
                            "rule:",
                            "  pattern: $A",
                            "message: demo",
                            "metadata:",
                            "  category: business" if rule_path.startswith("business/") else "  category: base",
                        ]
                    ),
                    encoding="utf-8",
                )

            config = load_review_config(repo_path, str(config_path))
            catalog = load_ast_grep_rule_catalog(str(rules_root))
            filtered = filter_ast_grep_rule_catalog(catalog, [config], languages=["java"])

        self.assertEqual(
            set(filtered),
            {
                "java.base.logging",
                "java.gift.reward",
                "java.gift.idempotency",
                "java.gift.pool",
                "java.activity.failure_compensation",
            },
        )

    def test_ast_grep_rule_loader_ignores_required_context_metadata(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rules_root = Path(tmpdir)
            rule_path = rules_root / "demo.yml"
            rule_path.write_text(
                "\n".join(
                    [
                        "id: demo.required_context",
                        "language: Cpp",
                        "rule:",
                        "  pattern: foo()",
                        "message: demo",
                        "metadata:",
                        "  required_context:",
                        "    control_flow: true",
                    ]
                ),
                encoding="utf-8",
            )

            catalog = load_ast_grep_rule_catalog(str(rules_root))

        meta = catalog["demo.required_context"]
        self.assertFalse(hasattr(meta, "required_context"))
        self.assertNotIn("required_context", meta.metadata)

    def test_default_review_config_does_not_discover_external_spec_skills(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config = create_default_review_config(Path(tmpdir))

        self.assertEqual(config.max_rules_per_block, 20)

    def test_write_bundle_json_keeps_compatibility_alias(self):
        bundle = ReviewBundle(
            commit=CommitMetadata(commit_id="abc123", base_commit="base123"),
            repo_path="/tmp/repo",
            snapshot_dir="/tmp/repo/.code-review/snapshots/abc123",
            config_path="<default>",
            files=[
                DiffFile(
                    old_path="src/demo.cpp",
                    file_path="src/demo.cpp",
                    change_type="M",
                    language="cpp",
                    patch="",
                    content="",
                )
            ],
            review_blocks=[],
            ast_contexts={},
            rule_selection={},
            analysis_context={"block#1": {"ast_grep_rule_count": 1}},
            matched_rules={},
            semantic_candidates=[],
            evidence_packs={},
            summary="summary",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "bundle.json"
            write_bundle_json(bundle, output_path)
            content = output_path.read_text(encoding="utf-8")

        self.assertIn('"analysis_context"', content)
        self.assertIn('"features"', content)

    def test_rule_recall_builder_ignores_graph_candidate_context_in_v3(self):
        block = ReviewBlock(
            block_id="src/a.cpp#1",
            file_path="src/a.cpp",
            language="cpp",
            scope_kind="function",
            scope_name="Process",
            start_line=1,
            end_line=5,
            added_lines=[3],
            diff_text="    3 + DoSomething();",
            snippet="    3 + DoSomething();",
        )
        catalog = {
            "demo.primary": AstGrepRuleMeta(
                rule_id="demo.primary",
                title="primary",
                category="base",
            ),
            "demo.candidate": AstGrepRuleMeta(
                rule_id="demo.candidate",
                title="candidate",
                category="base",
            ),
        }
        hits = [
            AstGrepHit(
                rule_id="demo.primary",
                file_path="src/a.cpp",
                start_line=3,
                end_line=3,
                lines=[3],
            ),
            AstGrepHit(
                rule_id="demo.candidate",
                file_path="src/b.cpp",
                start_line=10,
                end_line=10,
                lines=[10],
            ),
        ]
        graph_context = {
            block.block_id: {
                "expanded_functions": [
                    {
                        "name": "DoSomething",
                        "file_path": "src/b.cpp",
                        "line_start": 8,
                        "line_end": 12,
                    }
                ],
                "call_chains": [{"display": "Process -> DoSomething"}],
            }
        }

        matched = build_recalled_rules(
            [block],
            hits,
            catalog,
            graph_context,
            top_k=10,
        )[block.block_id]

        self.assertEqual([rule.rule_id for rule in matched], ["demo.primary"])
        self.assertEqual(matched[0].match_tier, "primary")


if __name__ == "__main__":
    unittest.main()
