import getpass
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


DEFAULT_AUTH_PATH = Path.home() / ".code-review-auth.json"
GITLAB_TOKEN_ENV_KEYS = ("GITLAB_TOKEN", "GITLAB_PRIVATE_TOKEN", "PRIVATE_TOKEN")


class GitLabApiError(RuntimeError):
    def __init__(self, status_code: int, payload: str, reason: str = ""):
        self.status_code = status_code
        self.payload = payload
        message = f"GitLab API returned HTTP {status_code}: {payload.strip() or reason}"
        super().__init__(message)


@dataclass
class GitLabMergeRequestUrl:
    host_url: str
    project_path: str
    encoded_project_path: str
    mr_iid: str
    api_url: str


@dataclass
class GitLabMergeRequestRef:
    commit_id: str
    base_commit: str
    snapshot_sha: str
    review_source: Dict[str, Any]


def parse_gitlab_mr_url(url: str) -> GitLabMergeRequestUrl:
    parsed = urlsplit(url.strip())
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"invalid GitLab MR URL: {url}")

    parts = [part for part in parsed.path.strip("/").split("/") if part]
    try:
        marker_index = parts.index("-")
    except ValueError as error:
        raise ValueError(f"GitLab MR URL must contain '/-/merge_requests/': {url}") from error
    if marker_index + 2 >= len(parts) or parts[marker_index + 1] != "merge_requests":
        raise ValueError(f"GitLab MR URL must contain '/-/merge_requests/<iid>': {url}")
    project_parts = parts[:marker_index]
    if not project_parts:
        raise ValueError(f"GitLab MR URL does not contain a project path: {url}")
    mr_iid = parts[marker_index + 2]
    if not mr_iid:
        raise ValueError(f"GitLab MR URL does not contain a merge request iid: {url}")

    project_path = "/".join(project_parts)
    encoded_project_path = quote(project_path, safe="")
    host_url = f"{parsed.scheme}://{parsed.netloc}"
    api_url = (
        f"{host_url}/api/v4/projects/{encoded_project_path}"
        f"/merge_requests/{mr_iid}"
    )
    return GitLabMergeRequestUrl(
        host_url=host_url,
        project_path=project_path,
        encoded_project_path=encoded_project_path,
        mr_iid=mr_iid,
        api_url=api_url,
    )


def _load_auth_file(auth_path: Path = DEFAULT_AUTH_PATH) -> Dict[str, Any]:
    if not auth_path.is_file():
        return {}
    raw = auth_path.read_text(encoding="utf-8").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid auth file JSON: {auth_path}") from error
    if not isinstance(data, dict):
        raise ValueError(f"auth file root must be a JSON object: {auth_path}")
    return data


def _write_auth_file(data: Dict[str, Any], auth_path: Path = DEFAULT_AUTH_PATH) -> None:
    auth_path.parent.mkdir(parents=True, exist_ok=True)
    auth_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(auth_path, 0o600)


def save_gitlab_token(
    host_url: str,
    token: str,
    auth_path: Path = DEFAULT_AUTH_PATH,
) -> None:
    if not token:
        raise ValueError("cannot save an empty GitLab token")
    data = _load_auth_file(auth_path)
    gitlab = data.setdefault("gitlab", {})
    if not isinstance(gitlab, dict):
        raise ValueError(f"auth file field 'gitlab' must be an object: {auth_path}")
    gitlab[host_url.rstrip("/")] = {"token": token}
    _write_auth_file(data, auth_path)


def load_saved_gitlab_token(
    host_url: str,
    auth_path: Path = DEFAULT_AUTH_PATH,
) -> str:
    data = _load_auth_file(auth_path)
    gitlab = data.get("gitlab") or {}
    if not isinstance(gitlab, dict):
        return ""
    item = gitlab.get(host_url.rstrip("/")) or {}
    if not isinstance(item, dict):
        return ""
    return str(item.get("token") or "")


def resolve_gitlab_token(
    cli_token: str = "",
    host_url: str = "",
    auth_path: Path = DEFAULT_AUTH_PATH,
) -> str:
    token, _source = resolve_gitlab_token_with_source(cli_token, host_url, auth_path)
    return token


def resolve_gitlab_token_with_source(
    cli_token: str = "",
    host_url: str = "",
    auth_path: Path = DEFAULT_AUTH_PATH,
) -> Tuple[str, str]:
    if cli_token:
        return cli_token, "cli"
    for key in GITLAB_TOKEN_ENV_KEYS:
        value = os.environ.get(key)
        if value:
            return value, f"env:{key}"
    if host_url:
        token = load_saved_gitlab_token(host_url, auth_path)
        if token:
            return token, "saved"
    return "", ""


def prompt_for_gitlab_token(
    host_url: str,
    auth_path: Path = DEFAULT_AUTH_PATH,
    refresh_existing: bool = False,
) -> str:
    if not sys.stdin.isatty():
        if refresh_existing:
            raise RuntimeError(
                "Saved GitLab token was rejected for "
                f"{host_url}. Stdin is not interactive, so it cannot be refreshed. "
                "Run from a terminal once, or pass --gitlab-token <token> "
                "--save-gitlab-token."
            )
        raise RuntimeError(
            "GitLab token is required for "
            f"{host_url}. No token was found in --gitlab-token, "
            f"{'/'.join(GITLAB_TOKEN_ENV_KEYS)}, or {auth_path}, "
            "and stdin is not interactive. Run from a terminal once, or pass "
            "--gitlab-token <token> --save-gitlab-token."
        )
    try:
        action = "Refresh" if refresh_existing else "GitLab"
        token = getpass.getpass(
            f"{action} token for {host_url} (will be saved to {auth_path}): "
        ).strip()
    except (EOFError, KeyboardInterrupt) as error:
        raise RuntimeError("GitLab token input was cancelled") from error
    if not token:
        raise ValueError("GitLab token cannot be empty")
    save_gitlab_token(host_url, token, auth_path)
    return token


def _http_get_json(url: str, token: str = "", timeout: int = 30) -> Dict[str, Any]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "code-review-gitlab-mr/1.0",
    }
    if token:
        headers["PRIVATE-TOKEN"] = token
    request = Request(url, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except HTTPError as error:
        payload = error.read().decode("utf-8", errors="replace")
        raise GitLabApiError(error.code, payload, str(error.reason)) from error
    except URLError as error:
        raise RuntimeError(f"failed to call GitLab API: {error.reason}") from error
    data = json.loads(body)
    if not isinstance(data, dict):
        raise RuntimeError(f"unexpected GitLab API response type: {type(data).__name__}")
    return data


def fetch_gitlab_mr_ref(
    mr_url: str,
    token: str = "",
    timeout: int = 30,
    auth_path: Path = DEFAULT_AUTH_PATH,
    save_token: bool = False,
    prompt_for_token: bool = False,
) -> GitLabMergeRequestRef:
    parsed = parse_gitlab_mr_url(mr_url)
    if save_token:
        if not token:
            raise ValueError("--save-gitlab-token requires --gitlab-token")
        save_gitlab_token(parsed.host_url, token, auth_path)
    resolved_token, token_source = resolve_gitlab_token_with_source(
        token,
        host_url=parsed.host_url,
        auth_path=auth_path,
    )
    if prompt_for_token and not resolved_token:
        resolved_token = prompt_for_gitlab_token(parsed.host_url, auth_path)
        token_source = "prompt"
    try:
        data = _http_get_json(parsed.api_url, token=resolved_token, timeout=timeout)
    except GitLabApiError as error:
        if (
            prompt_for_token
            and token_source == "saved"
            and error.status_code in {401, 403, 404}
        ):
            resolved_token = prompt_for_gitlab_token(
                parsed.host_url,
                auth_path,
                refresh_existing=True,
            )
            data = _http_get_json(parsed.api_url, token=resolved_token, timeout=timeout)
        else:
            raise
    diff_refs = data.get("diff_refs") or {}
    base_sha = str(diff_refs.get("base_sha") or "")
    head_sha = str(diff_refs.get("head_sha") or data.get("sha") or "")
    start_sha = str(diff_refs.get("start_sha") or "")
    if not base_sha or not head_sha:
        raise ValueError(
            "GitLab MR response does not contain usable diff_refs.base_sha/head_sha"
        )

    review_source = {
        "source_type": "gitlab_merge_request",
        "mode": "source-diff",
        "mr_url": data.get("web_url") or mr_url,
        "host_url": parsed.host_url,
        "project_path": parsed.project_path,
        "project_id": data.get("project_id"),
        "mr_id": data.get("id"),
        "mr_iid": data.get("iid") or parsed.mr_iid,
        "title": data.get("title"),
        "state": data.get("state"),
        "source_branch": data.get("source_branch"),
        "target_branch": data.get("target_branch"),
        "base_sha": base_sha,
        "head_sha": head_sha,
        "start_sha": start_sha,
        "merge_commit_sha": data.get("merge_commit_sha"),
        "squash_commit_sha": data.get("squash_commit_sha"),
        "api_url": parsed.api_url,
        "diff_source": "local_git_from_gitlab_diff_refs",
        "snapshot_policy": "materialize_full_head_sha_snapshot",
    }
    return GitLabMergeRequestRef(
        commit_id=head_sha,
        base_commit=base_sha,
        snapshot_sha=head_sha,
        review_source=review_source,
    )
