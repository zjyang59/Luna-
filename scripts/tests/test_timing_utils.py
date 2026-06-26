import sys
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

from reporting import TimingRecorder  # noqa: E402


class TimingRecorderTest(unittest.TestCase):
    def test_records_stage_duration_and_total_elapsed_with_fake_clock(self):
        values = iter([10.0, 10.25, 10.50, 10.75, 11.25, 11.25])
        recorder = TimingRecorder(clock=lambda: next(values))

        with recorder.stage("snapshot"):
            pass
        with recorder.stage("diff"):
            pass

        data = recorder.to_dict()

        self.assertEqual(data["stages"][0]["name"], "snapshot")
        self.assertEqual(data["stages"][0]["seconds"], 0.25)
        self.assertEqual(data["stages"][0]["milliseconds"], 250)
        self.assertEqual(data["stages"][1]["name"], "diff")
        self.assertEqual(data["stages"][1]["seconds"], 0.5)
        self.assertEqual(data["total_seconds"], 1.25)
        self.assertEqual(data["total_milliseconds"], 1250)

    def test_marks_failed_stage_and_reraises_exception(self):
        values = iter([1.0, 1.0, 1.1, 1.2])
        recorder = TimingRecorder(clock=lambda: next(values))

        with self.assertRaisesRegex(RuntimeError, "boom"):
            with recorder.stage("ast-grep"):
                raise RuntimeError("boom")

        data = recorder.to_dict()

        self.assertEqual(data["stages"][0]["name"], "ast-grep")
        self.assertEqual(data["stages"][0]["status"], "failed")
        self.assertEqual(data["stages"][0]["seconds"], 0.1)
        self.assertEqual(data["total_seconds"], 0.2)


if __name__ == "__main__":
    unittest.main()
