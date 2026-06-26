import tempfile
import unittest
from pathlib import Path

try:
    import yaml  # noqa: F401
    YAML_AVAILABLE = True
except ModuleNotFoundError:
    YAML_AVAILABLE = False

from luna.ruleset_cli import sync_rulesets


@unittest.skipUnless(YAML_AVAILABLE, "PyYAML is not installed")
class RulesetCliTest(unittest.TestCase):
    def test_sync_rulesets_clones_git_rulesets_to_cache(self):
        calls = []

        def runner(cmd, cwd=None):
            calls.append((list(cmd), cwd))
            if cmd[0:2] == ["git", "clone"]:
                destination = Path(cmd[3])
                (destination / ".git").mkdir(parents=True)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo = root / "repo"
            repo.mkdir()
            cache = root / "cache"
            (repo / ".luna.rulesets.yaml").write_text(
                "\n".join(
                    [
                        "schema_version: 1",
                        "rulesets:",
                        "  base:",
                        "    source: local",
                        "    path: ./rules",
                        "  remote:",
                        "    source: git",
                        "    repo: https://example.com/rules.git",
                        "    ref: main",
                    ]
                ),
                encoding="utf-8",
            )

            result = sync_rulesets(repo, cache_dir=cache, runner=runner)

        self.assertIn("skip local ruleset: base", result)
        self.assertIn(f"synced git ruleset: remote -> {cache.resolve() / 'remote'}", result)
        self.assertEqual(calls[0][0], ["git", "clone", "https://example.com/rules.git", str(cache.resolve() / "remote")])
        self.assertEqual(calls[1][0], ["git", "checkout", "main"])


if __name__ == "__main__":
    unittest.main()
