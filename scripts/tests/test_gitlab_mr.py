import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

from gitlab_mr import (  # noqa: E402
    GitLabApiError,
    GitLabMergeRequestRef,
    fetch_gitlab_mr_ref,
    parse_gitlab_mr_url,
    resolve_gitlab_token,
    save_gitlab_token,
)


class GitLabMergeRequestTest(unittest.TestCase):
    def test_parse_gitlab_mr_url_extracts_host_project_and_iid(self):
        parsed = parse_gitlab_mr_url(
            "https://git.sysop.bigo.sg/ta/ta-project-revenue/-/merge_requests/1"
        )

        self.assertEqual(parsed.host_url, "https://git.sysop.bigo.sg")
        self.assertEqual(parsed.project_path, "ta/ta-project-revenue")
        self.assertEqual(parsed.encoded_project_path, "ta%2Fta-project-revenue")
        self.assertEqual(parsed.mr_iid, "1")
        self.assertEqual(
            parsed.api_url,
            "https://git.sysop.bigo.sg/api/v4/projects/ta%2Fta-project-revenue/merge_requests/1",
        )

    def test_resolve_gitlab_token_prefers_cli_then_environment(self):
        with patch.dict(os.environ, {"GITLAB_TOKEN": "env-token"}, clear=True):
            self.assertEqual(resolve_gitlab_token("cli-token"), "cli-token")
            self.assertEqual(resolve_gitlab_token(""), "env-token")

    def test_resolve_gitlab_token_reads_saved_host_token(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth_path = Path(tmpdir) / "auth.json"
            save_gitlab_token("https://git.sysop.bigo.sg", "saved-token", auth_path)

            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    resolve_gitlab_token(
                        "",
                        host_url="https://git.sysop.bigo.sg",
                        auth_path=auth_path,
                    ),
                    "saved-token",
                )

            data = json.loads(auth_path.read_text(encoding="utf-8"))
            self.assertEqual(data["gitlab"]["https://git.sysop.bigo.sg"]["token"], "saved-token")
            self.assertEqual(auth_path.stat().st_mode & 0o777, 0o600)

    def test_save_gitlab_token_accepts_empty_auth_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth_path = Path(tmpdir) / "auth.json"
            auth_path.write_text("", encoding="utf-8")

            save_gitlab_token("https://git.sysop.bigo.sg", "saved-token", auth_path)

            self.assertEqual(
                resolve_gitlab_token(
                    "",
                    host_url="https://git.sysop.bigo.sg",
                    auth_path=auth_path,
                ),
                "saved-token",
            )

    @patch("gitlab_mr._http_get_json")
    def test_fetch_gitlab_mr_ref_uses_diff_refs_for_source_diff_review(self, mock_get):
        mock_get.return_value = {
            "id": 765988,
            "iid": 1,
            "project_id": 20017,
            "title": "Dev 99141",
            "state": "opened",
            "source_branch": "dev-99141",
            "target_branch": "master",
            "sha": "0ad07b67e7c2e71c6e2c4eaea569f8ea2285c576",
            "merge_commit_sha": None,
            "squash_commit_sha": None,
            "diff_refs": {
                "base_sha": "833ba8215ed294ccf9232293813ce7ed6d57b726",
                "head_sha": "0ad07b67e7c2e71c6e2c4eaea569f8ea2285c576",
                "start_sha": "833ba8215ed294ccf9232293813ce7ed6d57b726",
            },
            "web_url": "https://git.sysop.bigo.sg/ta/ta-project-revenue/-/merge_requests/1",
        }

        ref = fetch_gitlab_mr_ref(
            "https://git.sysop.bigo.sg/ta/ta-project-revenue/-/merge_requests/1",
            token="secret-token",
        )

        self.assertIsInstance(ref, GitLabMergeRequestRef)
        self.assertEqual(ref.commit_id, "0ad07b67e7c2e71c6e2c4eaea569f8ea2285c576")
        self.assertEqual(ref.base_commit, "833ba8215ed294ccf9232293813ce7ed6d57b726")
        self.assertEqual(ref.snapshot_sha, ref.commit_id)
        self.assertEqual(ref.review_source["source_type"], "gitlab_merge_request")
        self.assertEqual(ref.review_source["mode"], "source-diff")
        self.assertNotIn("secret-token", json.dumps(ref.review_source, ensure_ascii=False))
        self.assertEqual(
            mock_get.call_args.args[0],
            "https://git.sysop.bigo.sg/api/v4/projects/ta%2Fta-project-revenue/merge_requests/1",
        )
        self.assertEqual(mock_get.call_args.kwargs["token"], "secret-token")

    @patch("gitlab_mr._http_get_json")
    def test_fetch_gitlab_mr_ref_rejects_missing_diff_refs(self, mock_get):
        mock_get.return_value = {
            "iid": 1,
            "diff_refs": {"base_sha": "", "head_sha": ""},
        }

        with self.assertRaises(ValueError):
            fetch_gitlab_mr_ref(
                "https://git.sysop.bigo.sg/ta/ta-project-revenue/-/merge_requests/1",
                token="secret-token",
            )

    @patch("gitlab_mr._http_get_json")
    @patch("gitlab_mr.getpass.getpass", return_value="prompt-token")
    @patch("gitlab_mr.sys.stdin.isatty", return_value=True)
    def test_fetch_gitlab_mr_ref_prompts_and_saves_when_no_token(
        self,
        _mock_isatty,
        mock_getpass,
        mock_get,
    ):
        mock_get.return_value = {
            "iid": 1,
            "diff_refs": {
                "base_sha": "base-sha",
                "head_sha": "head-sha",
            },
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            auth_path = Path(tmpdir) / "auth.json"
            with patch.dict(os.environ, {}, clear=True):
                ref = fetch_gitlab_mr_ref(
                    "https://git.sysop.bigo.sg/ta/ta-project-revenue/-/merge_requests/1",
                    auth_path=auth_path,
                    prompt_for_token=True,
                )

            self.assertEqual(ref.commit_id, "head-sha")
            self.assertEqual(mock_get.call_args.kwargs["token"], "prompt-token")
            mock_getpass.assert_called_once()
            data = json.loads(auth_path.read_text(encoding="utf-8"))
            self.assertEqual(
                data["gitlab"]["https://git.sysop.bigo.sg"]["token"],
                "prompt-token",
            )
            self.assertEqual(auth_path.stat().st_mode & 0o777, 0o600)

    @patch("gitlab_mr._http_get_json")
    @patch("gitlab_mr.getpass.getpass")
    def test_fetch_gitlab_mr_ref_uses_saved_token_without_prompt(self, mock_getpass, mock_get):
        mock_get.return_value = {
            "iid": 1,
            "diff_refs": {
                "base_sha": "base-sha",
                "head_sha": "head-sha",
            },
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            auth_path = Path(tmpdir) / "auth.json"
            save_gitlab_token("https://git.sysop.bigo.sg", "saved-token", auth_path)
            with patch.dict(os.environ, {}, clear=True):
                ref = fetch_gitlab_mr_ref(
                    "https://git.sysop.bigo.sg/ta/ta-project-revenue/-/merge_requests/1",
                    auth_path=auth_path,
                    prompt_for_token=True,
                )

        self.assertEqual(ref.commit_id, "head-sha")
        self.assertEqual(mock_get.call_args.kwargs["token"], "saved-token")
        mock_getpass.assert_not_called()

    @patch("gitlab_mr._http_get_json")
    @patch("gitlab_mr.sys.stdin.isatty", return_value=False)
    def test_fetch_gitlab_mr_ref_requires_token_before_network_when_non_interactive(
        self,
        _mock_isatty,
        mock_get,
    ):
        with tempfile.TemporaryDirectory() as tmpdir:
            auth_path = Path(tmpdir) / "auth.json"
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "--gitlab-token <token>"):
                    fetch_gitlab_mr_ref(
                        "https://git.sysop.bigo.sg/ta/ta-project-revenue/-/merge_requests/1",
                        auth_path=auth_path,
                        prompt_for_token=True,
                    )

        mock_get.assert_not_called()

    @patch("gitlab_mr._http_get_json")
    @patch("gitlab_mr.getpass.getpass", return_value="new-token")
    @patch("gitlab_mr.sys.stdin.isatty", return_value=True)
    def test_fetch_gitlab_mr_ref_reprompts_when_saved_token_is_rejected(
        self,
        _mock_isatty,
        mock_getpass,
        mock_get,
    ):
        mock_get.side_effect = [
            GitLabApiError(404, '{"message":"404 Project Not Found"}'),
            {
                "iid": 1,
                "diff_refs": {
                    "base_sha": "base-sha",
                    "head_sha": "head-sha",
                },
            },
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            auth_path = Path(tmpdir) / "auth.json"
            save_gitlab_token("https://git.sysop.bigo.sg", "old-token", auth_path)
            with patch.dict(os.environ, {}, clear=True):
                ref = fetch_gitlab_mr_ref(
                    "https://git.sysop.bigo.sg/ta/ta-project-revenue/-/merge_requests/1",
                    auth_path=auth_path,
                    prompt_for_token=True,
                )

            data = json.loads(auth_path.read_text(encoding="utf-8"))

        self.assertEqual(ref.commit_id, "head-sha")
        self.assertEqual(mock_get.call_args_list[0].kwargs["token"], "old-token")
        self.assertEqual(mock_get.call_args_list[1].kwargs["token"], "new-token")
        mock_getpass.assert_called_once()
        self.assertEqual(
            data["gitlab"]["https://git.sysop.bigo.sg"]["token"],
            "new-token",
        )


if __name__ == "__main__":
    unittest.main()
