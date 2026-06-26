import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from luna.gitlab_publish import post_gitlab_mr_note, resolve_report_path


class GitLabPublishTest(unittest.TestCase):
    def test_resolve_report_path_uses_latest_report(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir)
            code_review = repo / ".code-review"
            code_review.mkdir()
            first = code_review / "ai_review_111111111111.md"
            second = code_review / "ai_review_222222222222.md"
            first.write_text("first", encoding="utf-8")
            second.write_text("second", encoding="utf-8")

            self.assertEqual(resolve_report_path(repo), second.resolve())

    @patch("luna.gitlab_publish.urlopen")
    def test_post_gitlab_mr_note_posts_json_body(self, mock_urlopen):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"id": 1, "web_url": "https://git/note/1"}'

        mock_urlopen.return_value = Response()

        result = post_gitlab_mr_note(
            "https://git.example.com/group/project/-/merge_requests/7",
            token="token",
            body="report",
        )

        request = mock_urlopen.call_args.args[0]
        self.assertEqual(result["id"], 1)
        self.assertIn("/api/v4/projects/group%2Fproject/merge_requests/7/notes", request.full_url)
        self.assertEqual(request.headers["Private-token"], "token")
        self.assertEqual(request.data, b'{"body": "report"}')


if __name__ == "__main__":
    unittest.main()
