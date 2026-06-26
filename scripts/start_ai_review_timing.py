import argparse
from pathlib import Path

from reporting import start_ai_review_timing
from reporting import resolve_model_name


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mark the start time for the final AI review phase."
    )
    parser.add_argument("--repo-path", required=True)
    parser.add_argument("--commit-id", required=True)
    parser.add_argument(
        "--model-name",
        default="",
        help="Model name used for final AI review; falls back to env vars.",
    )
    parser.add_argument(
        "--started-at-epoch",
        type=float,
        default=0.0,
        help="Testing hook: override the start time as epoch seconds.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    repo_path = Path(args.repo_path).resolve()
    model_name = resolve_model_name(args.model_name)
    timing = start_ai_review_timing(
        repo_path=repo_path,
        commit_id=args.commit_id,
        model_name=model_name,
        started_at_epoch_seconds=args.started_at_epoch,
    )
    print(
        "Started AI review timing: "
        f"{repo_path / '.code-review' / ('ai_review_timing_' + args.commit_id[:12] + '.json')} "
        f"at {timing.get('started_at', '')}"
    )


if __name__ == "__main__":
    main()
