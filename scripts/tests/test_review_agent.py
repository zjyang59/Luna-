import tempfile
import unittest
from pathlib import Path

from luna.review_agent import (
    RgSnapshotSearchTool,
    build_group_prompt,
    complete_with_tool_loop,
    render_dry_run,
    resolve_index_path,
    run_serial_review,
)


class FakeProvider:
    model = "fake-model"

    def __init__(self):
        self.messages = []

    def complete(self, messages):
        self.messages.append(messages)
        return "No findings."


class FakeToolProvider:
    model = "fake-model"

    def __init__(self):
        self.messages = []

    def create_message(self, messages, tools=None):
        self.messages.append((messages, tools))
        if not any(message.get("role") == "tool" for message in messages):
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {
                            "name": "rg_snapshot_search",
                            "arguments": '{"pattern": "danger", "path_glob": "*.cpp", "max_results": 5}',
                        },
                    }
                ],
            }
        return {"role": "assistant", "content": "No findings."}

    def complete(self, messages):
        return "No findings."


class ReviewAgentTest(unittest.TestCase):
    def test_resolve_index_path_uses_commit_prefix(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir)
            code_review = repo / ".code-review"
            code_review.mkdir()
            index = code_review / "review_index_abcdef123456.json"
            index.write_text("{}", encoding="utf-8")

            self.assertEqual(
                resolve_index_path(repo, commit_id="abcdef1234567890"),
                index.resolve(),
            )

    def test_run_serial_review_reads_group_packets_and_renders_markdown(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            packet = root / "block.md"
            packet.write_text(
                "# Review Block - a.cpp#1\n\n- Added lines: `2`\n",
                encoding="utf-8",
            )
            index = {
                "repo_path": str(root),
                "commit": {"commit_id": "abc123", "base_commit": "base123"},
                "review_groups": [
                    {
                        "group_id": "group-001-demo",
                        "title": "demo",
                        "priority": "P0",
                        "review_depth": "full",
                        "files": ["a.cpp"],
                        "block_packet_paths": [{"markdown_path": str(packet)}],
                    }
                ],
            }
            provider = FakeProvider()

            report = run_serial_review(index, provider, provider_name="fake")

        self.assertIn("# Luna Review Report", report)
        self.assertIn("## group-001-demo - demo", report)
        self.assertIn("No findings.", report)
        self.assertEqual(len(provider.messages), 1)
        self.assertIn("Review packets:", provider.messages[0][1]["content"])

    def test_run_serial_review_can_reuse_cache(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            packet = root / "block.md"
            packet.write_text("# Review Block - a.cpp#1\n", encoding="utf-8")
            cache_dir = root / "cache"
            index = {
                "repo_path": str(root),
                "commit": {"commit_id": "abc123", "base_commit": "base123"},
                "review_groups": [
                    {
                        "group_id": "group-001-demo",
                        "title": "demo",
                        "priority": "P0",
                        "review_depth": "full",
                        "files": ["a.cpp"],
                        "block_packet_paths": [{"markdown_path": str(packet)}],
                    }
                ],
            }
            first_provider = FakeProvider()
            second_provider = FakeProvider()

            run_serial_review(index, first_provider, provider_name="fake", cache_dir=cache_dir)
            run_serial_review(index, second_provider, provider_name="fake", cache_dir=cache_dir)

        self.assertEqual(len(first_provider.messages), 1)
        self.assertEqual(len(second_provider.messages), 0)

    def test_build_group_prompt_contains_required_finding_format(self):
        prompt = build_group_prompt(
            {"commit": {"commit_id": "abc", "base_commit": "base"}},
            {"group_id": "g1", "title": "demo", "priority": "P0", "review_depth": "full"},
            ["packet"],
        )

        self.assertIn("#### [严重程度] 问题简述", prompt)
        self.assertIn("packet", prompt)

    def test_render_dry_run_includes_prompts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            packet = Path(tmpdir) / "block.md"
            packet.write_text("packet", encoding="utf-8")
            markdown = render_dry_run(
                {
                    "commit": {"commit_id": "abc", "base_commit": "base"},
                    "review_groups": [
                        {
                            "group_id": "g1",
                            "title": "demo",
                            "priority": "P0",
                            "review_depth": "full",
                            "block_packet_paths": [{"markdown_path": str(packet)}],
                        }
                    ],
                }
            )

        self.assertIn("# Luna Review Dry Run Prompts", markdown)
        self.assertIn("packet", markdown)

    def test_rg_snapshot_search_tool_returns_matches(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            snapshot = Path(tmpdir)
            (snapshot / "a.cpp").write_text("int danger = 1;\nint safe = 2;\n", encoding="utf-8")
            tool = RgSnapshotSearchTool(snapshot)

            result = tool.run({"pattern": "danger", "path_glob": "*.cpp"})

        self.assertIn("a.cpp", result)
        self.assertIn("danger", result)

    def test_tool_loop_executes_rg_snapshot_search(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            snapshot = Path(tmpdir)
            (snapshot / "a.cpp").write_text("int danger = 1;\n", encoding="utf-8")
            provider = FakeToolProvider()
            result = complete_with_tool_loop(
                provider,
                [
                    {"role": "system", "content": "system"},
                    {"role": "user", "content": "user"},
                ],
                RgSnapshotSearchTool(snapshot),
            )

        self.assertEqual(result, "No findings.")
        self.assertEqual(len(provider.messages), 2)
        second_messages, _tools = provider.messages[1]
        self.assertTrue(any(message.get("role") == "tool" for message in second_messages))


if __name__ == "__main__":
    unittest.main()
