import json
import os
import shutil
import subprocess
import textwrap
import unittest
from pathlib import Path

from review_commit import default_ast_checker_container
from rule_recall import _ensure_docker_ast_checker


SKILL_ROOT = Path(__file__).resolve().parents[2]
DOCKER_AST_ROOT = Path(os.environ.get("CPP_REVIEW_AST_TEST_ROOT", "/data/yangziji/ast"))
DOCKER_WORKSPACE = DOCKER_AST_ROOT / "workspaces" / "base-rule-test"
CONTAINER_WORKSPACE = "/workspace/workspaces/base-rule-test"
AST_CHECKER_CONTAINER = default_ast_checker_container()


class AstGrepBaseRuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        warnings = []
        try:
            _ensure_docker_ast_checker(AST_CHECKER_CONTAINER, "", "0.42.1", warnings)
        except Exception as exc:
            raise unittest.SkipTest(
                f"{AST_CHECKER_CONTAINER} docker container with ast-grep is unavailable: {exc}"
            )

        if DOCKER_WORKSPACE.exists():
            try:
                shutil.rmtree(DOCKER_WORKSPACE)
            except OSError as exc:
                raise unittest.SkipTest(
                    f"docker ast-grep workspace is not cleanable: {DOCKER_WORKSPACE}: {exc}"
                )
        DOCKER_WORKSPACE.mkdir(parents=True)
        (DOCKER_WORKSPACE / "sgconfig.yml").write_text("ruleDirs:\n  - rules\n", encoding="utf-8")
        shutil.copytree(SKILL_ROOT / "ast-grep" / "rules", DOCKER_WORKSPACE / "rules")
        (DOCKER_WORKSPACE / "sample.cpp").write_text(
            textwrap.dedent(
                r'''
                #include <cstdlib>
                #include <future>
                #include <map>
                #include <memory>
                #include <string>
                #include <vector>

                void demo() {
                  redis.Set("profile:user:1", value);
                  redis->SetEx("profile:user:1", 60, value);
                  RedisClient::HGetAll("profile:user:1");
                  auto moved = std::move(name);
                  return std::move(moved);
                  fut.get();
                  bthread_join(tid, nullptr);
                  int n = std::stoi(text);
                  int m = atoi(raw);
                  json["uid"].asInt64();
                  for (auto item : items) {
                    result.push_back(item);
                  }
                  auto existing = table[key];
                  std::shared_ptr<Foo> ptr;
                  auto owned = std::make_shared<Foo>();
                }
                '''
            ),
            encoding="utf-8",
        )

    def test_base_rules_match_common_cpp_call_forms(self):
        proc = subprocess.run(
            [
                "sudo",
                "-n",
                "docker",
                "exec",
                "-w",
                CONTAINER_WORKSPACE,
                AST_CHECKER_CONTAINER,
                "ast-grep",
                "scan",
                "--config",
                "sgconfig.yml",
                "--json=stream",
                "--threads",
                "1",
                "sample.cpp",
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rule_ids = {
            json.loads(line)["ruleId"]
            for line in proc.stdout.splitlines()
            if line.strip()
        }

        expected = {
            "cpp.cache.redis_key_design",
            "cpp.cache.redis_write_ttl",
            "cpp.cache.redis_bulk_command",
            "cpp.move_semantics.std_move_review",
            "cpp.concurrency.blocking_wait",
            "cpp.exception.throwing_or_risky_conversion",
            "cpp.exception.try_catch_json",
            "cpp.memory.container_growth_in_loop",
            "cpp.stl.map_lookup",
            "cpp.stl.smart_pointer_ownership",
        }
        self.assertTrue(expected.issubset(rule_ids), sorted(expected - rule_ids))


if __name__ == "__main__":
    unittest.main()
