from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Protocol


DEFAULT_BASE_URL = "https://api.openai.com/v1"


class ChatProvider(Protocol):
    model: str

    def create_message(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]] | None = None,
    ) -> Dict[str, Any]:
        ...

    def complete(self, messages: List[Dict[str, str]]) -> str:
        ...


@dataclass
class OpenAICompatibleProvider:
    api_key: str
    model: str
    base_url: str = DEFAULT_BASE_URL
    temperature: float = 0.1
    timeout_seconds: int = 120

    def create_message(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]] | None = None,
    ) -> Dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        data = self._request(payload)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("provider response did not contain choices")
        message = choices[0].get("message") or {}
        if not isinstance(message, dict):
            raise RuntimeError("provider response message is invalid")
        return message

    def complete(self, messages: List[Dict[str, str]]) -> str:
        message = self.create_message(messages)
        content = str(message.get("content") or "").strip()
        if not content:
            raise RuntimeError("provider response content is empty")
        return content

    def _request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        endpoint = self._endpoint()
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"provider request failed with HTTP {exc.code}: {error_body}"
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"provider request failed: {exc}") from exc

        data = json.loads(body)
        if not isinstance(data, dict):
            raise RuntimeError("provider response root is not an object")
        return data

    def _endpoint(self) -> str:
        base = (self.base_url or DEFAULT_BASE_URL).rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"


@dataclass
class RgSnapshotSearchTool:
    snapshot_dir: Path
    timeout_seconds: int = 30
    default_max_results: int = 80
    max_output_chars: int = 12000

    @staticmethod
    def schema() -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": "rg_snapshot_search",
                "description": (
                    "Search the materialized commit snapshot with ripgrep. "
                    "Use this for caller, callee, config, field, lock, state, protocol, and test context."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pattern": {
                            "type": "string",
                            "description": "ripgrep regex pattern to search for",
                        },
                        "path_glob": {
                            "type": "string",
                            "description": "optional ripgrep -g glob, for example '*.cpp' or 'services/foo/**'",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "maximum matching lines to return",
                        },
                        "context_lines": {
                            "type": "integer",
                            "description": "number of context lines around each match",
                        },
                    },
                    "required": ["pattern"],
                    "additionalProperties": False,
                },
            },
        }

    def run(self, arguments: Dict[str, Any]) -> str:
        pattern = str(arguments.get("pattern") or "").strip()
        if not pattern:
            return "ERROR: pattern is required"
        if not self.snapshot_dir.is_dir():
            return f"ERROR: snapshot directory not found: {self.snapshot_dir}"

        max_results = _bounded_int(arguments.get("max_results"), 1, 300, self.default_max_results)
        context_lines = _bounded_int(arguments.get("context_lines"), 0, 5, 2)
        path_glob = str(arguments.get("path_glob") or "").strip()

        cmd = [
            "rg",
            "--line-number",
            "--no-heading",
            "--color",
            "never",
            "--context",
            str(context_lines),
            pattern,
        ]
        if path_glob:
            cmd.extend(["-g", path_glob])
        cmd.append(".")

        try:
            proc = subprocess.run(
                cmd,
                cwd=self.snapshot_dir,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.timeout_seconds,
                check=False,
            )
        except FileNotFoundError:
            return "ERROR: rg is not installed or not on PATH"
        except subprocess.TimeoutExpired:
            return f"ERROR: rg timed out after {self.timeout_seconds}s"

        if proc.returncode == 1:
            return "No matches."
        if proc.returncode not in (0, 1):
            return f"ERROR: rg exited with {proc.returncode}: {(proc.stderr or '').strip()}"

        lines = (proc.stdout or "").splitlines()
        limited = lines[:max_results]
        output = "\n".join(limited)
        if len(lines) > max_results:
            output += f"\n... truncated: {len(lines) - max_results} additional lines omitted"
        if len(output) > self.max_output_chars:
            output = output[: self.max_output_chars] + "\n... truncated by output size"
        return output or "No matches."


def _bounded_int(value: Any, minimum: int, maximum: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="luna review",
        description="Run a serial AI review over prepared Luna review groups."
    )
    parser.add_argument("--repo-path", default=".", help="Repository path. Defaults to current directory.")
    parser.add_argument("--commit-id", default="", help="Commit id used to find .code-review/review_index_<sha>.json.")
    parser.add_argument("--index-file", default="", help="Explicit review_index JSON path.")
    parser.add_argument("--output-file", default="", help="Markdown output path. Defaults under .code-review/.")
    parser.add_argument("--provider", default="openai-compatible", choices=["openai-compatible"])
    parser.add_argument("--base-url", default=os.environ.get("LUNA_BASE_URL") or os.environ.get("VIBE_REVIEW_BASE_URL") or os.environ.get("OPENAI_BASE_URL") or DEFAULT_BASE_URL)
    parser.add_argument("--api-key", default=os.environ.get("LUNA_API_KEY") or os.environ.get("VIBE_REVIEW_API_KEY") or os.environ.get("OPENAI_API_KEY") or "")
    parser.add_argument("--model", default=os.environ.get("LUNA_MODEL") or os.environ.get("VIBE_REVIEW_MODEL") or os.environ.get("OPENAI_MODEL") or "")
    parser.add_argument("--temperature", type=float, default=0.1)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--max-groups", type=int, default=0, help="Review at most N groups. 0 means all groups.")
    parser.add_argument("--concurrency", type=int, default=1, help="Number of review groups to process concurrently.")
    parser.add_argument("--cache", action="store_true", help="Cache per-group model outputs under .code-review/review-cache/.")
    parser.add_argument("--cache-dir", default="", help="Override review cache directory.")
    parser.add_argument(
        "--enable-tools",
        action="store_true",
        help="Allow the model to call rg_snapshot_search over the prepared snapshot.",
    )
    parser.add_argument("--max-tool-rounds", type=int, default=4)
    parser.add_argument("--tool-timeout", type=int, default=30)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write the prompts that would be sent to the model without calling the provider.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def resolve_index_path(repo_path: Path, commit_id: str = "", index_file: str = "") -> Path:
    if index_file:
        path = Path(index_file).expanduser()
        if not path.is_absolute():
            path = repo_path / path
        path = path.resolve()
        if not path.exists():
            raise FileNotFoundError(f"review index not found: {path}")
        return path

    code_review_dir = repo_path / ".code-review"
    if commit_id:
        candidate = code_review_dir / f"review_index_{commit_id[:12]}.json"
        if not candidate.exists():
            raise FileNotFoundError(f"review index not found: {candidate}")
        return candidate.resolve()

    candidates = sorted(
        code_review_dir.glob("review_index_*.json"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(
            f"no review_index_*.json found under {code_review_dir}; run `luna prepare` first"
        )
    return candidates[0].resolve()


def load_review_index(index_path: Path) -> Dict[str, Any]:
    data = json.loads(index_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"review index root must be an object: {index_path}")
    return data


def default_output_path(repo_path: Path, index: Dict[str, Any]) -> Path:
    commit = index.get("commit") or {}
    commit_id = str(commit.get("commit_id") or "unknown")
    return repo_path / ".code-review" / f"ai_review_{commit_id[:12]}.md"


def load_group_packets(group: Dict[str, Any]) -> List[str]:
    packet_texts: List[str] = []
    for path_info in group.get("block_packet_paths") or []:
        markdown_path = str(path_info.get("markdown_path") or "").strip()
        if not markdown_path:
            continue
        path = Path(markdown_path).expanduser()
        if path.exists():
            packet_texts.append(path.read_text(encoding="utf-8"))
    return packet_texts


def build_system_prompt(tools_enabled: bool = False) -> str:
    lines = [
        "You are Luna, a strict code review agent.",
        "Report only concrete correctness, reliability, security, concurrency, data consistency, or compatibility risks.",
        "Every finding must be anchored to an added line listed in the review packet.",
        "Treat ast-grep rule matches as recall signals, not proof.",
        "If a group has no actionable issue, return exactly: No findings.",
        "Return Markdown only.",
    ]
    if tools_enabled:
        lines.append(
            "When packet context is insufficient, call rg_snapshot_search to inspect the materialized snapshot before deciding."
        )
    return "\n".join(lines)


def build_group_prompt(index: Dict[str, Any], group: Dict[str, Any], packet_markdowns: List[str]) -> str:
    commit = index.get("commit") or {}
    lines = [
        f"# Review group: {group.get('group_id', '')}",
        "",
        f"- Title: {group.get('title', '')}",
        f"- Priority/depth: {group.get('priority', '')}/{group.get('review_depth', '')}",
        f"- Commit: {commit.get('commit_id', '')}",
        f"- Base: {commit.get('base_commit', '')}",
        f"- Files: {', '.join(str(item) for item in group.get('files', []) or [])}",
        "",
        "Required finding format:",
        "",
        "#### [严重程度] 问题简述",
        "",
        "- **命中规范**: `<rule_id/source>` or `[规范外发现]`",
        "- **规范要求**: concrete requirement; use `当前无已匹配规范` for out-of-spec findings",
        "- **违反位置**: `path:line` and the line must be one of added_lines",
        "- **问题分析**: explain why the added code creates the risk",
        "- **修复建议**: concrete fix",
        "- **规则补充建议**: required for out-of-spec findings",
        "",
        "Review packets:",
        "",
    ]
    for index_, packet in enumerate(packet_markdowns, start=1):
        lines.extend(
            [
                f"## Packet {index_}",
                "",
                packet.strip(),
                "",
            ]
        )
    return "\n".join(lines).strip() + "\n"


def render_report_header(index: Dict[str, Any], model: str, provider_name: str) -> str:
    commit = index.get("commit") or {}
    source = index.get("review_source") or {}
    lines = [
        "# Luna Review Report",
        "",
        f"- Repo: `{index.get('repo_path', '')}`",
        f"- Commit: `{commit.get('commit_id', '')}`",
        f"- Base: `{commit.get('base_commit', '')}`",
        f"- Provider: `{provider_name}`",
        f"- Model: `{model}`",
        f"- Generated at: `{time.strftime('%Y-%m-%d %H:%M:%S %z')}`",
    ]
    if source:
        lines.append(f"- Review source: `{source.get('source_type', '')}`")
    return "\n".join(lines) + "\n\n"


def _cache_key(
    model: str,
    provider_name: str,
    system_prompt: str,
    user_prompt: str,
    tools_enabled: bool,
) -> str:
    digest = hashlib.sha256()
    for item in [model, provider_name, system_prompt, user_prompt, str(tools_enabled)]:
        digest.update(item.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _read_cache(cache_dir: Path, key: str) -> str:
    path = cache_dir / f"{key}.json"
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return str(data.get("content") or "")


def _write_cache(cache_dir: Path, key: str, content: str, metadata: Dict[str, Any]) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{key}.json"
    payload = {
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
        "metadata": metadata,
        "content": content,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def complete_with_tool_loop(
    provider: ChatProvider,
    messages: List[Dict[str, Any]],
    search_tool: RgSnapshotSearchTool,
    max_tool_rounds: int = 4,
) -> str:
    tools = [search_tool.schema()]
    working_messages = list(messages)
    max_tool_rounds = max(0, int(max_tool_rounds or 0))

    for _round in range(max_tool_rounds + 1):
        message = provider.create_message(working_messages, tools=tools)
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            content = str(message.get("content") or "").strip()
            if not content:
                raise RuntimeError("provider response content is empty")
            return content

        working_messages.append(_assistant_tool_call_message(message))
        for tool_call in tool_calls:
            working_messages.append(_execute_tool_call(tool_call, search_tool))

    working_messages.append(
        {
            "role": "user",
            "content": "Tool-call budget is exhausted. Produce the final Markdown review now.",
        }
    )
    message = provider.create_message(working_messages, tools=None)
    content = str(message.get("content") or "").strip()
    if not content:
        raise RuntimeError("provider response content is empty after tool budget exhaustion")
    return content


def _assistant_tool_call_message(message: Dict[str, Any]) -> Dict[str, Any]:
    result = {
        "role": "assistant",
        "content": message.get("content") or "",
        "tool_calls": message.get("tool_calls") or [],
    }
    return result


def _execute_tool_call(tool_call: Dict[str, Any], search_tool: RgSnapshotSearchTool) -> Dict[str, Any]:
    call_id = str(tool_call.get("id") or "")
    function = tool_call.get("function") or {}
    name = str(function.get("name") or "")
    raw_args = str(function.get("arguments") or "{}")
    try:
        arguments = json.loads(raw_args)
    except json.JSONDecodeError as exc:
        content = f"ERROR: invalid tool arguments JSON: {exc}"
    else:
        if name != "rg_snapshot_search":
            content = f"ERROR: unknown tool: {name}"
        elif not isinstance(arguments, dict):
            content = "ERROR: tool arguments must be a JSON object"
        else:
            content = search_tool.run(arguments)
    return {
        "role": "tool",
        "tool_call_id": call_id,
        "name": name,
        "content": content,
    }


def run_serial_review(
    index: Dict[str, Any],
    provider: ChatProvider,
    provider_name: str,
    max_groups: int = 0,
    search_tool: RgSnapshotSearchTool | None = None,
    max_tool_rounds: int = 4,
    concurrency: int = 1,
    cache_dir: Path | None = None,
) -> str:
    groups = list(index.get("review_groups") or [])
    if max_groups > 0:
        groups = groups[:max_groups]

    parts = [render_report_header(index, provider.model, provider_name)]
    concurrency = max(1, int(concurrency or 1))

    if concurrency == 1:
        results = [
            _review_group(
                index=index,
                group=group,
                provider=provider,
                provider_name=provider_name,
                search_tool=search_tool,
                max_tool_rounds=max_tool_rounds,
                cache_dir=cache_dir,
            )
            for group in groups
        ]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [
                executor.submit(
                    _review_group,
                    index,
                    group,
                    provider,
                    provider_name,
                    search_tool,
                    max_tool_rounds,
                    cache_dir,
                )
                for group in groups
            ]
            results = [future.result() for future in futures]

    for group, response in results:
        parts.append(
            f"## {group.get('group_id', '')} - {group.get('title', '')}\n\n{response.strip()}\n\n"
        )
    return "".join(parts)


def _review_group(
    index: Dict[str, Any],
    group: Dict[str, Any],
    provider: ChatProvider,
    provider_name: str,
    search_tool: RgSnapshotSearchTool | None,
    max_tool_rounds: int,
    cache_dir: Path | None,
) -> tuple[Dict[str, Any], str]:
    packet_markdowns = load_group_packets(group)
    if not packet_markdowns:
        return group, "No packet content found."
    prompt = build_group_prompt(index, group, packet_markdowns)
    system_prompt = build_system_prompt(tools_enabled=search_tool is not None)
    key = _cache_key(
        provider.model,
        provider_name,
        system_prompt,
        prompt,
        tools_enabled=search_tool is not None,
    )
    if cache_dir is not None:
        cached = _read_cache(cache_dir, key)
        if cached:
            return group, cached
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]
    if search_tool is not None:
        response = complete_with_tool_loop(
            provider,
            messages,
            search_tool=search_tool,
            max_tool_rounds=max_tool_rounds,
        )
    else:
        response = provider.complete(messages)
    if cache_dir is not None:
        _write_cache(
            cache_dir,
            key,
            response,
            {
                "group_id": group.get("group_id", ""),
                "provider": provider_name,
                "model": provider.model,
                "tools_enabled": search_tool is not None,
            },
        )
    return group, response


def render_dry_run(index: Dict[str, Any], max_groups: int = 0) -> str:
    groups = list(index.get("review_groups") or [])
    if max_groups > 0:
        groups = groups[:max_groups]
    parts = ["# Luna Review Dry Run Prompts\n\n"]
    for group in groups:
        parts.append(f"## {group.get('group_id', '')} - {group.get('title', '')}\n\n")
        parts.append("### System\n\n")
        parts.append("```text\n" + build_system_prompt(tools_enabled=True) + "\n```\n\n")
        parts.append("### User\n\n")
        parts.append("```text\n" + build_group_prompt(index, group, load_group_packets(group)) + "```\n\n")
    return "".join(parts)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    repo_path = Path(args.repo_path).expanduser().resolve()
    index_path = resolve_index_path(repo_path, args.commit_id, args.index_file)
    index = load_review_index(index_path)

    output_path = Path(args.output_file).expanduser() if args.output_file else default_output_path(repo_path, index)
    if not output_path.is_absolute():
        output_path = repo_path / output_path

    if args.dry_run:
        markdown = render_dry_run(index, max_groups=args.max_groups)
    else:
        if not args.model:
            raise SystemExit("missing model; pass --model or set LUNA_MODEL/VIBE_REVIEW_MODEL/OPENAI_MODEL")
        if not args.api_key:
            raise SystemExit("missing api key; pass --api-key or set LUNA_API_KEY/VIBE_REVIEW_API_KEY/OPENAI_API_KEY")
        provider = OpenAICompatibleProvider(
            api_key=args.api_key,
            model=args.model,
            base_url=args.base_url,
            temperature=args.temperature,
            timeout_seconds=args.timeout,
        )
        search_tool = None
        if args.enable_tools:
            snapshot_dir = Path(str(index.get("snapshot_dir") or "")).expanduser()
            if not snapshot_dir.is_absolute():
                snapshot_dir = repo_path / snapshot_dir
            search_tool = RgSnapshotSearchTool(
                snapshot_dir=snapshot_dir.resolve(),
                timeout_seconds=args.tool_timeout,
            )
        cache_dir = None
        if args.cache:
            cache_dir = (
                Path(args.cache_dir).expanduser()
                if args.cache_dir
                else repo_path / ".code-review" / "review-cache"
            )
        markdown = run_serial_review(
            index,
            provider=provider,
            provider_name=args.provider,
            max_groups=args.max_groups,
            search_tool=search_tool,
            max_tool_rounds=args.max_tool_rounds,
            concurrency=args.concurrency,
            cache_dir=cache_dir,
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown, encoding="utf-8")
    print(f"Wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
