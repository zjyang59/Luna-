from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from scripts.gitlab_mr import (
    DEFAULT_AUTH_PATH,
    parse_gitlab_mr_url,
    resolve_gitlab_token,
)


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="luna publish-gitlab",
        description="Post a Luna markdown report as a GitLab merge request note.",
    )
    parser.add_argument("--mr-url", required=True, help="GitLab merge request URL.")
    parser.add_argument("--repo-path", default=".", help="Repository path used to resolve default report paths.")
    parser.add_argument("--commit-id", default="", help="Commit id used to find .code-review/ai_review_<sha>.md.")
    parser.add_argument("--input-file", default="", help="Markdown report path. Defaults to latest ai_review_*.md.")
    parser.add_argument("--gitlab-token", default=os.environ.get("GITLAB_TOKEN") or os.environ.get("GITLAB_PRIVATE_TOKEN") or os.environ.get("PRIVATE_TOKEN") or "")
    parser.add_argument("--gitlab-auth-file", default="", help="Auth file for saved GitLab tokens. Defaults to ~/.code-review-auth.json.")
    parser.add_argument("--timeout", type=int, default=30)
    return parser.parse_args(list(argv) if argv is not None else None)


def resolve_report_path(repo_path: Path, commit_id: str = "", input_file: str = "") -> Path:
    if input_file:
        path = Path(input_file).expanduser()
        if not path.is_absolute():
            path = repo_path / path
        if not path.exists():
            raise FileNotFoundError(f"review report not found: {path}")
        return path.resolve()

    code_review_dir = repo_path / ".code-review"
    if commit_id:
        candidate = code_review_dir / f"ai_review_{commit_id[:12]}.md"
        if not candidate.exists():
            raise FileNotFoundError(f"review report not found: {candidate}")
        return candidate.resolve()

    candidates = sorted(
        code_review_dir.glob("ai_review_*.md"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"no ai_review_*.md found under {code_review_dir}")
    return candidates[0].resolve()


def post_gitlab_mr_note(mr_url: str, token: str, body: str, timeout: int = 30) -> dict:
    parsed = parse_gitlab_mr_url(mr_url)
    url = f"{parsed.api_url}/notes"
    request = Request(
        url,
        data=json.dumps({"body": body}).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "PRIVATE-TOKEN": token,
            "User-Agent": "luna-gitlab-publish/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8")
    except HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitLab note post failed with HTTP {exc.code}: {error_body}") from exc
    except URLError as exc:
        raise RuntimeError(f"GitLab note post failed: {exc.reason}") from exc
    data = json.loads(payload or "{}")
    return data if isinstance(data, dict) else {}


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    repo_path = Path(args.repo_path).expanduser().resolve()
    report_path = resolve_report_path(repo_path, args.commit_id, args.input_file)
    body = report_path.read_text(encoding="utf-8")
    if not body.strip():
        raise SystemExit(f"review report is empty: {report_path}")

    parsed = parse_gitlab_mr_url(args.mr_url)
    auth_path = Path(args.gitlab_auth_file).expanduser() if args.gitlab_auth_file else DEFAULT_AUTH_PATH
    token = resolve_gitlab_token(args.gitlab_token, host_url=parsed.host_url, auth_path=auth_path)
    if not token:
        raise SystemExit(
            "missing GitLab token; pass --gitlab-token or set GITLAB_TOKEN/GITLAB_PRIVATE_TOKEN/PRIVATE_TOKEN"
        )
    note = post_gitlab_mr_note(args.mr_url, token=token, body=body, timeout=args.timeout)
    print(f"Posted GitLab MR note: {note.get('web_url') or note.get('id') or parsed.api_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
