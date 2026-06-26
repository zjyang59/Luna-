import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

import review_commit  # noqa: E402
from rule_context import (  # noqa: E402
    load_project_review_config,
    load_ruleset_registry,
    resolve_project_rule_context,
)
from rule_recall import (  # noqa: E402
    _build_scan_commands,
    _create_docker_ast_checker,
    _docker_container_has_host_mount,
    _ensure_docker_ripgrep,
    _ensure_local_ast_grep,
    default_docker_ast_host_root,
    default_docker_ast_root,
    build_rg_snapshot_search_config,
    scan_ast_grep_hits,
)
from models import DiffFile, ReviewBlock  # noqa: E402


class ReviewCommitCliTest(unittest.TestCase):
    def test_codegraphcontext_flags_are_not_supported(self):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--commit-id",
                "abc123",
                "--enable-codegraphcontext",
            ],
        ):
            with self.assertRaises(SystemExit):
                review_commit.parse_args()

    def test_ast_grep_runner_defaults_to_docker(self):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--commit-id",
                "abc123",
            ],
        ):
            args = review_commit.parse_args()

        self.assertEqual(args.ast_grep_runner, "docker")

    @patch("platform.system", return_value="Darwin")
    def test_ast_grep_runner_defaults_to_local_on_non_linux(self, _mock_system):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--commit-id",
                "abc123",
            ],
        ):
            args = review_commit.parse_args()

        self.assertEqual(args.ast_grep_runner, "local")
        self.assertFalse(args.ast_checker_container_auto)

    def test_docker_runner_defaults_to_user_container(self):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--commit-id",
                "abc123",
            ],
        ), patch("review_commit.getpass.getuser", return_value="alice"), patch(
            "review_commit.os.getpid", return_value=4321
        ):
            args = review_commit.parse_args()

        self.assertEqual(args.ast_checker_container, "ast-checker-alice")

    def test_docker_runner_keeps_explicit_container_name(self):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--commit-id",
                "abc123",
                "--ast-checker-container",
                "shared-ast-checker",
            ],
        ), patch("review_commit.getpass.getuser", return_value="alice"), patch(
            "review_commit.os.getpid", return_value=4321
        ):
            args = review_commit.parse_args()

        self.assertEqual(args.ast_checker_container, "shared-ast-checker")

    def test_default_docker_ast_root_uses_data_user_ast_session(self):
        with patch("rule_recall.getpass.getuser", return_value="bob"), patch(
            "rule_recall.os.getpid", return_value=9876
        ):
            self.assertEqual(default_docker_ast_host_root(), Path("/data/bob/ast"))
            self.assertEqual(default_docker_ast_root(), Path("/data/bob/ast/9876"))

    @patch("platform.system", return_value="Darwin")
    def test_non_linux_rejects_explicit_docker_runner(self, _mock_system):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--commit-id",
                "abc123",
                "--ast-grep-runner",
                "docker",
            ],
        ):
            with self.assertRaises(SystemExit):
                review_commit.parse_args()

    def test_rule_context_matches_project_path_and_resolves_rulesets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo_path = root / "repo"
            repo_path.mkdir()
            cpp_rules = root / "rules" / "cpp-base" / "yml"
            gift_rules = root / "rules" / "business-gift" / "yml"
            cpp_rules.mkdir(parents=True)
            gift_rules.mkdir(parents=True)
            (repo_path / ".luna.yaml").write_text(
                "\n".join(
                    [
                        "schema_version: 1",
                        "defaults:",
                        "  rulesets:",
                        "    - cpp-base",
                        "projects:",
                        "  - name: gift-service",
                        "    paths:",
                        "      - svc/gift/**",
                        "    rulesets:",
                        "      - cpp-base",
                        "      - business-gift",
                    ]
                ),
                encoding="utf-8",
            )
            (repo_path / ".luna.rulesets.yaml").write_text(
                "\n".join(
                    [
                        "schema_version: 1",
                        "rulesets:",
                        "  cpp-base:",
                        "    source: local",
                        f"    path: {cpp_rules}",
                        "  business-gift:",
                        "    source: local",
                        f"    path: {gift_rules}",
                    ]
                ),
                encoding="utf-8",
            )

            config = load_project_review_config(repo_path)
            registry = load_ruleset_registry(repo_path)
            context = resolve_project_rule_context(
                repo_path,
                "svc/gift/a.cpp",
                config,
                registry,
            )

        self.assertEqual(context.project_name, "gift-service")
        self.assertEqual(context.matched_path_patterns, ["svc/gift/**"])
        self.assertEqual(context.rulesets, ["cpp-base", "business-gift"])
        self.assertEqual(context.rule_source_dirs, [cpp_rules.resolve(), gift_rules.resolve()])

    def test_resolve_effective_ast_grep_inputs_loads_all_yml_rules_from_rulesets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo_path = root / "repo"
            repo_path.mkdir()
            cpp_rules = root / "rules" / "cpp" / "yml"
            java_rules = root / "rules" / "java" / "yml"
            cpp_rules.mkdir(parents=True)
            java_rules.mkdir(parents=True)
            (cpp_rules / "cpp_rule.yml").write_text(
                "\n".join(
                    [
                        "id: cpp.demo",
                        "language: Cpp",
                        "rule:",
                        "  pattern: foo()",
                    ]
                ),
                encoding="utf-8",
            )
            (java_rules / "java_rule.yml").write_text(
                "\n".join(
                    [
                        "id: java.demo",
                        "language: Java",
                        "rule:",
                        "  pattern: bar()",
                    ]
                ),
                encoding="utf-8",
            )
            (repo_path / ".luna.yaml").write_text(
                "\n".join(
                    [
                        "schema_version: 1",
                        "projects:",
                        "  - name: svc",
                        "    paths:",
                        "      - svc/**",
                        "    rulesets:",
                        "      - cpp",
                        "      - java",
                    ]
                ),
                encoding="utf-8",
            )
            (repo_path / ".luna.rulesets.yaml").write_text(
                "\n".join(
                    [
                        "schema_version: 1",
                        "rulesets:",
                        "  cpp:",
                        "    source: local",
                        f"    path: {cpp_rules}",
                        "  java:",
                        "    source: local",
                        f"    path: {java_rules}",
                    ]
                ),
                encoding="utf-8",
            )
            blocks = [
                ReviewBlock(
                    block_id="svc/a.cpp#1",
                    file_path="svc/a.cpp",
                    language="cpp",
                    scope_kind="function",
                    scope_name="demo",
                    start_line=1,
                    end_line=1,
                    added_lines=[1],
                    diff_text="",
                    snippet="",
                )
            ]

            args = type(
                "Args",
                (),
                {
                    "ast_grep_config": "",
                    "ast_grep_rules_root": "",
                    "rule_config": "",
                    "ruleset_registry": "",
                    "ruleset_cache_dir": "",
                },
            )()
            sgconfig_path, rules_root, info = review_commit.resolve_effective_ast_grep_inputs(
                args,
                repo_path,
                blocks,
                repo_path / ".code-review",
                "abc123",
            )

            self.assertTrue(sgconfig_path.exists())
            self.assertEqual(sgconfig_path.read_text(encoding="utf-8"), "ruleDirs:\n  - rules\n")
            self.assertEqual(set(info["full_catalog"]), {"cpp.demo", "java.demo"})
            self.assertEqual(set(info["enabled_catalog"]), {"cpp.demo", "java.demo"})
            self.assertEqual(info["allowed_rule_ids_by_block"]["svc/a.cpp#1"], {"cpp.demo", "java.demo"})
            self.assertEqual(
                info["block_rule_source_dirs"]["svc/a.cpp#1"],
                [
                    str(cpp_rules.resolve()),
                    str(java_rules.resolve()),
                ],
            )
            self.assertTrue((rules_root / "001-cpp" / "cpp_rule.yml").exists())
            self.assertTrue((rules_root / "002-java" / "java_rule.yml").exists())
            self.assertEqual(
                info["rule_config_paths"],
                [str((repo_path / ".luna.yaml").resolve())],
            )
            self.assertEqual(info["block_project_names"]["svc/a.cpp#1"], "svc")
            self.assertEqual(info["block_rulesets"]["svc/a.cpp#1"], ["cpp", "java"])

    def test_resolve_effective_ast_grep_inputs_keeps_block_rule_source_metadata_per_project(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo_path = root / "repo"
            repo_path.mkdir()
            rules_a = root / "rules" / "svc_a" / "yml"
            rules_b = root / "rules" / "svc_b" / "yml"
            rules_a.mkdir(parents=True)
            rules_b.mkdir(parents=True)
            (rules_a / "a.yml").write_text(
                "id: svc_a.rule\nrule:\n  pattern: a()\n",
                encoding="utf-8",
            )
            (rules_b / "b.yml").write_text(
                "id: svc_b.rule\nrule:\n  pattern: b()\n",
                encoding="utf-8",
            )
            (repo_path / ".luna.yaml").write_text(
                "\n".join(
                    [
                        "schema_version: 1",
                        "projects:",
                        "  - name: svc-a",
                        "    paths:",
                        "      - svc_a/**",
                        "    rulesets:",
                        "      - svc-a",
                        "  - name: svc-b",
                        "    paths:",
                        "      - svc_b/**",
                        "    rulesets:",
                        "      - svc-b",
                    ]
                ),
                encoding="utf-8",
            )
            (repo_path / ".luna.rulesets.yaml").write_text(
                "\n".join(
                    [
                        "schema_version: 1",
                        "rulesets:",
                        "  svc-a:",
                        "    source: local",
                        f"    path: {rules_a}",
                        "  svc-b:",
                        "    source: local",
                        f"    path: {rules_b}",
                    ]
                ),
                encoding="utf-8",
            )
            blocks = [
                ReviewBlock(
                    block_id="svc_a/a.cpp#1",
                    file_path="svc_a/a.cpp",
                    language="cpp",
                    scope_kind="function",
                    scope_name="a",
                    start_line=1,
                    end_line=1,
                    added_lines=[1],
                    diff_text="",
                    snippet="",
                ),
                ReviewBlock(
                    block_id="svc_b/b.cpp#1",
                    file_path="svc_b/b.cpp",
                    language="cpp",
                    scope_kind="function",
                    scope_name="b",
                    start_line=1,
                    end_line=1,
                    added_lines=[1],
                    diff_text="",
                    snippet="",
                ),
            ]

            args = type(
                "Args",
                (),
                {
                    "ast_grep_config": "",
                    "ast_grep_rules_root": "",
                    "rule_config": "",
                    "ruleset_registry": "",
                    "ruleset_cache_dir": "",
                },
            )()
            _sgconfig_path, _rules_root, info = review_commit.resolve_effective_ast_grep_inputs(
                args,
                repo_path,
                blocks,
                repo_path / ".code-review",
                "abc123",
            )

            self.assertEqual(
                info["allowed_rule_ids_by_block"]["svc_a/a.cpp#1"],
                {"svc_a.rule"},
            )
            self.assertEqual(
                info["allowed_rule_ids_by_block"]["svc_b/b.cpp#1"],
                {"svc_b.rule"},
            )
            self.assertEqual(
                info["block_rule_source_dirs"]["svc_a/a.cpp#1"],
                [str(rules_a.resolve())],
            )
            self.assertEqual(
                info["block_rule_source_dirs"]["svc_b/b.cpp#1"],
                [str(rules_b.resolve())],
            )
            self.assertEqual(info["block_project_names"]["svc_a/a.cpp#1"], "svc-a")
            self.assertEqual(info["block_project_names"]["svc_b/b.cpp#1"], "svc-b")

    @patch("rule_recall._run_command")
    def test_create_docker_ast_checker_pulls_harbor_image_and_mounts_user_ast_root(self, mock_run):
        mock_run.return_value = type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        image = "harbor.bigo.sg/compile/ast-checker:0.0.1"

        with tempfile.TemporaryDirectory() as tmpdir:
            ast_host_root = Path(tmpdir) / "alice" / "ast"
            with patch("rule_recall.DOCKER_AST_HOST_ROOT", ast_host_root):
                _create_docker_ast_checker("ast-checker-alice", image)

        self.assertGreaterEqual(mock_run.call_count, 2)
        self.assertEqual(
            mock_run.call_args_list[0].args[0],
            ["sudo", "-n", "docker", "pull", image],
        )
        run_cmd = mock_run.call_args_list[1].args[0]
        self.assertEqual(run_cmd[:4], ["sudo", "-n", "docker", "run"])
        self.assertIn("--name", run_cmd)
        self.assertEqual(run_cmd[run_cmd.index("--name") + 1], "ast-checker-alice")
        self.assertIn("-v", run_cmd)
        self.assertEqual(
            run_cmd[run_cmd.index("-v") + 1],
            f"{ast_host_root}:/workspace:rw",
        )
        self.assertIn("-w", run_cmd)
        self.assertEqual(run_cmd[run_cmd.index("-w") + 1], "/workspace")
        self.assertIn(image, run_cmd)

    @patch("rule_recall._docker_container_exists", return_value=False)
    @patch("rule_recall._docker_container_running", return_value=True)
    @patch("rule_recall._docker_container_has_host_mount", return_value=True)
    @patch("rule_recall._ensure_docker_ripgrep")
    @patch("rule_recall._run_command")
    def test_ensure_docker_ast_checker_uses_harbor_image_by_default(
        self,
        mock_run,
        _mock_ripgrep,
        _mock_has_mount,
        _mock_running,
        _mock_exists,
    ):
        mock_run.side_effect = [
            type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
            type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
            type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
            type("Proc", (), {"returncode": 0, "stdout": "ast-grep 0.42.1\n", "stderr": ""})(),
        ]
        warnings = []

        from rule_recall import _ensure_docker_ast_checker

        _ensure_docker_ast_checker("ast-checker-alice", "", "0.42.1", warnings)

        self.assertEqual(
            mock_run.call_args_list[1].args[0],
            [
                "sudo",
                "-n",
                "docker",
                "pull",
                "harbor.bigo.sg/compile/ast-checker:0.0.1",
            ],
        )
        self.assertIn("harbor.bigo.sg/compile/ast-checker:0.0.1", warnings[0])

    def test_gitlab_mr_url_can_replace_commit_id(self):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--gitlab-mr-url",
                "https://git.sysop.bigo.sg/ta/demo/-/merge_requests/1",
            ],
        ):
            args = review_commit.parse_args()

        self.assertEqual(
            args.gitlab_mr_url,
            "https://git.sysop.bigo.sg/ta/demo/-/merge_requests/1",
        )
        self.assertEqual(args.commit_id, "")

    def test_gitlab_token_can_be_saved_to_custom_auth_file(self):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--gitlab-mr-url",
                "https://git.sysop.bigo.sg/ta/demo/-/merge_requests/1",
                "--gitlab-token",
                "token-value",
                "--save-gitlab-token",
                "--gitlab-auth-file",
                "/tmp/auth.json",
            ],
        ):
            args = review_commit.parse_args()

        self.assertEqual(args.gitlab_token, "token-value")
        self.assertTrue(args.save_gitlab_token)
        self.assertEqual(args.gitlab_auth_file, "/tmp/auth.json")

    def test_gitlab_mr_url_rejects_explicit_base_commit(self):
        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--gitlab-mr-url",
                "https://git.sysop.bigo.sg/ta/demo/-/merge_requests/1",
                "--base-commit",
                "base123",
            ],
        ):
            with self.assertRaises(SystemExit):
                review_commit.parse_args()

    @patch("review_commit.validate_repo_and_commit", side_effect=RuntimeError("stop after mr"))
    @patch("review_commit.fetch_gitlab_mr_ref")
    def test_gitlab_mr_mode_enables_token_prompt(self, mock_fetch, _mock_validate):
        mock_fetch.return_value = SimpleNamespace(
            commit_id="head-sha",
            base_commit="base-sha",
            review_source={},
        )

        with patch.object(
            sys,
            "argv",
            [
                "review_commit.py",
                "--repo-path",
                "/tmp/repo",
                "--gitlab-mr-url",
                "https://git.sysop.bigo.sg/ta/demo/-/merge_requests/1",
            ],
        ):
            with self.assertRaisesRegex(RuntimeError, "stop after mr"):
                review_commit.main()

        self.assertTrue(mock_fetch.call_args.kwargs["prompt_for_token"])

    def test_ast_grep_builds_local_scan_commands(self):
        warnings = []
        with patch("rule_recall._ensure_local_ast_grep") as mock_ensure:
            commands = _build_scan_commands(
                runner="local",
                snapshot_root=Path("/tmp/snapshot"),
                sgconfig_path=Path("/tmp/sgconfig.yml"),
                file_args=["/tmp/snapshot/a.cpp"],
                changed_files=[],
                warnings=warnings,
                docker_container="ast-checker",
                docker_image="",
                docker_ast_grep_version="0.42.1",
                docker_file_map={},
            )

        mock_ensure.assert_called_once_with("0.42.1", warnings)
        self.assertEqual(
            commands[0].cmd[:7],
            [
                "ast-grep",
                "scan",
                "--config",
                "/tmp/sgconfig.yml",
                "--json=stream",
                "--threads",
                "1",
            ],
        )
        self.assertIn("/tmp/snapshot/a.cpp", commands[0].cmd)

    @patch("platform.system", return_value="Darwin")
    @patch("rule_recall._run_command")
    def test_non_linux_docker_ast_checker_is_rejected_before_docker_probe(
        self,
        mock_run,
        _mock_system,
    ):
        from rule_recall import _ensure_docker_ast_checker

        with self.assertRaisesRegex(RuntimeError, "Linux"):
            _ensure_docker_ast_checker("ast-checker-alice", "", "0.42.1", [])

        mock_run.assert_not_called()

    @patch("rule_recall._run_command")
    def test_ensure_local_ast_grep_installs_when_command_is_missing(self, mock_run):
        mock_run.side_effect = [
            FileNotFoundError("ast-grep"),
            type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
            type("Proc", (), {"returncode": 0, "stdout": "ast-grep 0.42.1\n", "stderr": ""})(),
        ]
        warnings = []

        _ensure_local_ast_grep("0.42.1", warnings)

        self.assertEqual(
            mock_run.call_args_list[1].args[0],
            ["npm", "install", "-g", "@ast-grep/cli@0.42.1"],
        )
        self.assertIn("installed local ast-grep 0.42.1", warnings)

    def test_group_diff_files_by_enabled_rules_groups_by_per_file_rule_set(self):
        diff_files = [
            DiffFile(
                old_path="svc/a.cpp",
                file_path="svc/a.cpp",
                change_type="M",
                language="cpp",
                patch="",
                content="",
            ),
            DiffFile(
                old_path="svc/b.cpp",
                file_path="svc/b.cpp",
                change_type="M",
                language="cpp",
                patch="",
                content="",
            ),
            DiffFile(
                old_path="svc/c.cpp",
                file_path="svc/c.cpp",
                change_type="M",
                language="cpp",
                patch="",
                content="",
            ),
        ]
        review_blocks = [
            ReviewBlock(
                block_id="a#1",
                file_path="svc/a.cpp",
                language="cpp",
                scope_kind="function",
                scope_name="fa",
                start_line=1,
                end_line=3,
                added_lines=[2],
                diff_text="",
                snippet="",
            ),
            ReviewBlock(
                block_id="b#1",
                file_path="svc/b.cpp",
                language="cpp",
                scope_kind="function",
                scope_name="fb",
                start_line=1,
                end_line=3,
                added_lines=[2],
                diff_text="",
                snippet="",
            ),
            ReviewBlock(
                block_id="c#1",
                file_path="svc/c.cpp",
                language="cpp",
                scope_kind="function",
                scope_name="fc",
                start_line=1,
                end_line=3,
                added_lines=[2],
                diff_text="",
                snippet="",
            ),
        ]

        grouped = review_commit.group_diff_files_by_enabled_rules(
            diff_files,
            review_blocks,
            {
                "a#1": {"base.rule", "gift.rule"},
                "b#1": {"base.rule", "gift.rule"},
                "c#1": {"base.rule"},
            },
        )

        self.assertEqual(len(grouped), 2)
        grouped_by_rules = {
            tuple(rule_ids): [item.file_path for item in files]
            for rule_ids, files in grouped
        }
        self.assertEqual(grouped_by_rules[("base.rule", "gift.rule")], ["svc/a.cpp", "svc/b.cpp"])
        self.assertEqual(grouped_by_rules[("base.rule",)], ["svc/c.cpp"])

    def test_build_runner_info_records_effective_inputs(self):
        rg_snapshot_search = {
            "execution": "docker_exec",
            "snapshot_root": "/workspace/context-snapshots/demo",
            "command_template": "sudo -n docker exec -w /workspace/context-snapshots/demo ast-checker rg -n '<pattern>' .",
        }
        info = review_commit.build_runner_info(
            args=type(
                "Args",
                (),
                {
                    "ast_grep_runner": "docker",
                    "top_k_rules": 7,
                },
            )(),
            ast_grep_config=Path("/rules/sgconfig.yml"),
            ast_grep_rules_root=Path("/rules/rules"),
            ast_grep_rule_count=12,
            enabled_rule_count=5,
            config_paths=["/repo/svc/review_config.yaml", "<default>"],
            rule_config_paths=["/repo/.luna.yaml"],
            rg_snapshot_search=rg_snapshot_search,
            review_source={
                "source_type": "gitlab_merge_request",
                "mode": "source-diff",
                "mr_url": "https://git/mr/1",
            },
        )

        self.assertEqual(info["ast_grep_runner"], "docker")
        self.assertEqual(info["context_backend"], "rg_snapshot_search")
        self.assertEqual(info["context_execution"], "docker_exec")
        self.assertEqual(info["context_snapshot_root"], "/workspace/context-snapshots/demo")
        self.assertNotIn("codegraphcontext_enabled", info)
        self.assertEqual(info["ast_grep_rule_count"], 12)
        self.assertEqual(info["enabled_ast_grep_rule_count"], 5)
        self.assertEqual(info["review_config_paths"], ["<default>", "/repo/svc/review_config.yaml"])
        self.assertEqual(info["rule_config_paths"], ["/repo/.luna.yaml"])
        self.assertEqual(info["review_source"]["source_type"], "gitlab_merge_request")
        self.assertEqual(info["review_source"]["mode"], "source-diff")

    def test_build_context_query_protocol_records_rg_backend_options(self):
        protocol = review_commit.build_context_query_protocol(
            [],
            rg_snapshot_search={
                "execution": "docker_exec",
                "snapshot_root": "/workspace/context-snapshots/demo",
            },
        )

        self.assertEqual(
            protocol.backend_options["rg_snapshot_search"]["execution"],
            "docker_exec",
        )
        self.assertEqual(
            protocol.backend_options["rg_snapshot_search"]["snapshot_root"],
            "/workspace/context-snapshots/demo",
        )

    @patch("rule_recall._ensure_docker_ast_checker")
    def test_build_docker_rg_snapshot_search_config_stages_full_snapshot_and_uses_container_rg(
        self,
        mock_ensure,
    ):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            snapshot = tmp_path / "snapshot"
            (snapshot / "src").mkdir(parents=True)
            (snapshot / "src" / "demo.cpp").write_text("void demo() {}\n", encoding="utf-8")
            (snapshot / "src" / "broken-link.h").symlink_to("missing-target.h")
            ast_host_root = tmp_path / "ast"
            ast_root = ast_host_root / "4321"
            warnings = []

            with patch("rule_recall.DOCKER_AST_HOST_ROOT", ast_host_root), patch(
                "rule_recall.DOCKER_AST_ROOT", ast_root
            ):
                config = build_rg_snapshot_search_config(
                    snapshot,
                    runner="docker",
                    docker_container="ast-checker",
                    docker_image="",
                    docker_ast_grep_version="0.42.1",
                    warnings=warnings,
                )
                self.assertTrue(
                    (Path(config["host_staged_snapshot_root"]) / "src" / "demo.cpp").exists()
                )
                staged_link = Path(config["host_staged_snapshot_root"]) / "src" / "broken-link.h"
                self.assertTrue(staged_link.is_symlink())

        mock_ensure.assert_called_once()
        self.assertEqual(config["execution"], "docker_exec")
        self.assertEqual(config["container"], "ast-checker")
        self.assertEqual(config["snapshot_root"].split("/")[:4], ["", "workspace", "4321", "context-snapshots"])
        self.assertEqual(config["command"][:4], ["sudo", "-n", "docker", "exec"])
        self.assertIn("rg", config["command"])
        self.assertIn("rg -n '<pattern>' .", config["command_template"])

    @patch("rule_recall._run_command")
    def test_ensure_docker_ripgrep_requires_version_output_not_just_zero_exit(self, mock_run):
        mock_run.side_effect = [
            type("Proc", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
            type("Proc", (), {"returncode": 0, "stdout": "ripgrep 13.0.0\n", "stderr": ""})(),
        ]
        warnings = []

        _ensure_docker_ripgrep("ast-checker", warnings)

        self.assertEqual(mock_run.call_count, 2)
        self.assertIn("installed ripgrep", warnings[0])

    @patch("rule_recall._docker_container_inspect")
    def test_docker_container_mount_check_requires_expected_host_source(self, mock_inspect):
        mock_inspect.return_value = {
            "Mounts": [
                {
                    "Source": "/data/other/ast/1234",
                    "Destination": "/workspace",
                }
            ]
        }

        with patch("rule_recall.DOCKER_AST_HOST_ROOT", Path("/data/alice/ast")):
            self.assertFalse(_docker_container_has_host_mount("ast-checker-alice-4321"))

        mock_inspect.return_value = {
            "Mounts": [
                {
                    "Source": "/data/alice/ast",
                    "Destination": "/workspace",
                }
            ]
        }
        with patch("rule_recall.DOCKER_AST_HOST_ROOT", Path("/data/alice/ast")):
            self.assertTrue(_docker_container_has_host_mount("ast-checker-alice-4321"))


if __name__ == "__main__":
    unittest.main()
