import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

from reporting import (  # noqa: E402
    ai_review_timing_path,
    finish_ai_review_timing,
    inject_ai_review_timing,
    start_ai_review_timing,
)


class AiReviewTimingTest(unittest.TestCase):
    def test_start_and_finish_ai_review_timing_records_elapsed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_path = Path(tmpdir) / "repo"
            repo_path.mkdir()

            started = start_ai_review_timing(
                repo_path=repo_path,
                commit_id="abc123def4567890",
                model_name="gpt-5.4",
                started_at_epoch_seconds=100.0,
            )
            finished = finish_ai_review_timing(
                repo_path=repo_path,
                commit_id="abc123def4567890",
                model_name="gpt-5.4",
                ended_at_epoch_seconds=160.25,
            )

            marker_path = ai_review_timing_path(repo_path, "abc123def4567890")
            marker = json.loads(marker_path.read_text(encoding="utf-8"))

        self.assertEqual(started["status"], "started")
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["elapsed_seconds"], 60.25)
        self.assertEqual(finished["elapsed_milliseconds"], 60250)
        self.assertEqual(marker["status"], "completed")
        self.assertEqual(marker["model_name"], "gpt-5.4")
        self.assertEqual(marker["elapsed_seconds"], 60.25)

    def test_inject_ai_review_timing_adds_single_report_section(self):
        markdown = "# Findings\n\nhello\n"
        timing = {
            "model_name": "gpt-5.4",
            "started_at": "1970-01-01T00:01:40+00:00",
            "ended_at": "1970-01-01T00:02:40+00:00",
            "elapsed_seconds": 60.25,
            "elapsed_milliseconds": 60250,
        }

        updated = inject_ai_review_timing(markdown, timing)
        updated_again = inject_ai_review_timing(updated, timing)

        self.assertIn("## AI Review Timing", updated)
        self.assertIn("Model: `gpt-5.4`", updated)
        self.assertIn("Elapsed: 60.250s", updated)
        self.assertEqual(updated_again.count("## AI Review Timing"), 1)


if __name__ == "__main__":
    unittest.main()
