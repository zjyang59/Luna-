import unittest
from unittest.mock import patch

from luna import cli


class VibeReviewCliTest(unittest.TestCase):
    @patch("luna.cli._run_legacy_main")
    def test_prepare_forwards_to_review_commit(self, mock_run):
        mock_run.return_value = 0

        exit_code = cli.main(["prepare", "--repo-path", "/repo", "--commit-id", "abc123"])

        self.assertEqual(exit_code, 0)
        mock_run.assert_called_once_with(
            "review_commit",
            ["--repo-path", "/repo", "--commit-id", "abc123"],
            "prepare",
        )

    @patch("luna.cli._run_legacy_main")
    def test_write_forwards_to_write_review_result(self, mock_run):
        mock_run.return_value = 0

        exit_code = cli.main(["write", "--repo-path", "/repo", "--commit-id", "abc123"])

        self.assertEqual(exit_code, 0)
        mock_run.assert_called_once_with(
            "write_review_result",
            ["--repo-path", "/repo", "--commit-id", "abc123"],
            "write",
        )

    @patch("luna.review_agent.main")
    def test_review_forwards_to_review_agent(self, mock_review):
        mock_review.return_value = 0

        exit_code = cli.main(["review", "--repo-path", "/repo", "--commit-id", "abc123"])

        self.assertEqual(exit_code, 0)
        mock_review.assert_called_once_with(["--repo-path", "/repo", "--commit-id", "abc123"])

    @patch("luna.gitlab_publish.main")
    def test_publish_gitlab_forwards_to_gitlab_publish(self, mock_publish):
        mock_publish.return_value = 0

        exit_code = cli.main(["publish-gitlab", "--mr-url", "https://git/group/repo/-/merge_requests/1"])

        self.assertEqual(exit_code, 0)
        mock_publish.assert_called_once_with(["--mr-url", "https://git/group/repo/-/merge_requests/1"])

    @patch("luna.ruleset_cli.main")
    def test_ruleset_forwards_to_ruleset_cli(self, mock_ruleset):
        mock_ruleset.return_value = 0

        exit_code = cli.main(["ruleset", "sync", "--repo-path", "/repo"])

        self.assertEqual(exit_code, 0)
        mock_ruleset.assert_called_once_with(["sync", "--repo-path", "/repo"])

    def test_unknown_command_returns_usage_error(self):
        self.assertEqual(cli.main(["unknown"]), 2)


if __name__ == "__main__":
    unittest.main()
