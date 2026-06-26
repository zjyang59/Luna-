import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from language_adapters import (
    detect_language as registry_detect_language,
    get_adapter,
    is_code_file as registry_is_code_file,
)
from models import AstFileContext, CallSite, CommitMetadata, DiffFile, ReviewBlock, ScopeRange


NEW_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
OLD_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")


def _decode_process_output(data: Optional[bytes]) -> str:
    if not data:
        return ""
    return data.decode("utf-8", errors="replace")


def _archive_commit_paths(
    repo_path: Path,
    commit_id: str,
    snapshot_dir: Path,
    archive_paths: Sequence[str],
) -> None:
    archive_cmd = ["git", "archive", "--format=tar", commit_id]
    if archive_paths:
        archive_cmd.extend(["--", *archive_paths])
    extract_cmd = ["tar", "-xf", "-", "-C", str(snapshot_dir)]
    archive_proc = subprocess.Popen(
        archive_cmd,
        cwd=repo_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert archive_proc.stdout is not None
    extract_proc = subprocess.run(
        extract_cmd,
        stdin=archive_proc.stdout,
        capture_output=True,
        text=False,
        check=False,
    )
    archive_proc.stdout.close()
    archive_returncode = archive_proc.wait()
    archive_stderr = _decode_process_output(
        archive_proc.stderr.read() if archive_proc.stderr is not None else None
    )
    if archive_returncode != 0:
        raise RuntimeError(f"git archive failed for {commit_id}: {archive_stderr.strip()}")
    if extract_proc.returncode != 0:
        extract_stderr = _decode_process_output(extract_proc.stderr)
        raise RuntimeError(f"tar extract failed: {extract_stderr.strip()}")


def run_git(repo_path: Path, *args: str) -> str:
    cmd = ["git", *args]
    result = subprocess.run(
        cmd,
        cwd=repo_path,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git command failed: {' '.join(cmd)}\n{result.stderr.strip()}")
    return result.stdout


def validate_repo_and_commit(repo_path: str, commit_id: str) -> Path:
    repo = Path(repo_path).resolve()
    if not repo.exists():
        raise FileNotFoundError(f"repo_path not found: {repo}")
    inside = run_git(repo, "rev-parse", "--is-inside-work-tree").strip()
    if inside != "true":
        raise ValueError(f"not a git repository: {repo}")
    run_git(repo, "rev-parse", "--verify", commit_id)
    return repo


def resolve_base_commit(repo_path: Path, commit_id: str, base_commit: Optional[str]) -> str:
    if base_commit:
        run_git(repo_path, "rev-parse", "--verify", base_commit)
        return base_commit
    return run_git(repo_path, "rev-parse", f"{commit_id}^").strip()


def get_commit_metadata(repo_path: Path, commit_id: str, base_commit: str) -> CommitMetadata:
    fmt = "%H%n%an%n%ae%n%ad%n%s"
    lines = run_git(repo_path, "show", "--quiet", f"--format={fmt}", commit_id).splitlines()
    return CommitMetadata(
        commit_id=lines[0] if len(lines) > 0 else commit_id,
        author=lines[1] if len(lines) > 1 else "",
        author_email=lines[2] if len(lines) > 2 else "",
        date=lines[3] if len(lines) > 3 else "",
        subject=lines[4] if len(lines) > 4 else "",
        base_commit=base_commit,
    )


def is_code_file(file_path: str) -> bool:
    return registry_is_code_file(file_path)


def detect_language(file_path: str) -> str:
    return registry_detect_language(file_path)


def materialize_commit_snapshot(
    repo_path: Path,
    commit_id: str,
    snapshot_dir: Path,
    base_commit: Optional[str] = None,
) -> Path:
    """Export the exact tree of commit_id for AST/context lookup.

    The review flow must not read the current worktree. This snapshot keeps all
    context reads pinned to the reviewed commit.
    """
    snapshot_dir = snapshot_dir.resolve()
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    metadata_path = snapshot_dir / ".review_snapshot.json"
    if metadata_path.exists():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if metadata.get("commit_id") == commit_id:
            return snapshot_dir
        raise ValueError(
            f"snapshot_dir already contains another commit snapshot: {snapshot_dir}"
        )
    if any(snapshot_dir.iterdir()):
        raise ValueError(f"snapshot_dir must be empty before export: {snapshot_dir}")

    try:
        _archive_commit_paths(repo_path, commit_id, snapshot_dir, [])
    except RuntimeError:
        if not base_commit:
            raise
        shutil.rmtree(snapshot_dir)
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        archive_paths = [
            new_path
            for _status, _old_path, new_path in list_changed_code_files(
                repo_path,
                base_commit,
                commit_id,
            )
        ]
        _archive_commit_paths(repo_path, commit_id, snapshot_dir, archive_paths)

    metadata_path.write_text(
        json.dumps({"commit_id": commit_id}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return snapshot_dir


def _safe_show(repo_path: Path, commit_id: str, file_path: str) -> str:
    try:
        return run_git(repo_path, "show", f"{commit_id}:{file_path}")
    except RuntimeError:
        return ""


def list_changed_code_files(
    repo_path: Path,
    base_commit: str,
    commit_id: str,
) -> List[Tuple[str, str, str]]:
    stdout = run_git(
        repo_path,
        "diff",
        "--name-status",
        "--find-renames",
        "--diff-filter=AMR",
        base_commit,
        commit_id,
    )
    files: List[Tuple[str, str, str]] = []
    for raw_line in stdout.splitlines():
        if not raw_line.strip():
            continue
        parts = raw_line.split("\t")
        status = parts[0]
        if status.startswith("R") and len(parts) >= 3:
            old_path = parts[1]
            new_path = parts[2]
        elif len(parts) >= 2:
            old_path = parts[1]
            new_path = parts[1]
        else:
            continue
        if is_code_file(new_path):
            files.append((status, old_path, new_path))
    return files


def get_file_patch(
    repo_path: Path,
    base_commit: str,
    commit_id: str,
    old_path: str,
    new_path: str,
) -> str:
    args = [
        "diff",
        "--find-renames",
        "--unified=3",
        base_commit,
        commit_id,
        "--",
        old_path,
    ]
    if new_path != old_path:
        args.append(new_path)
    return run_git(repo_path, *args)


def parse_added_lines(patch: str) -> List[int]:
    added_lines: List[int] = []
    current_line = 0
    in_hunk = False
    for raw_line in patch.splitlines():
        header_match = NEW_HUNK_RE.match(raw_line)
        if header_match:
            current_line = int(header_match.group(1))
            in_hunk = True
            continue
        if not in_hunk or raw_line.startswith("+++"):
            continue
        if raw_line.startswith("+"):
            added_lines.append(current_line)
            current_line += 1
            continue
        if raw_line.startswith("-"):
            continue
        current_line += 1
    return added_lines


def parse_deleted_lines(patch: str) -> List[int]:
    deleted_lines: List[int] = []
    current_line = 0
    in_hunk = False
    for raw_line in patch.splitlines():
        header_match = OLD_HUNK_RE.match(raw_line)
        if header_match:
            current_line = int(header_match.group(1))
            in_hunk = True
            continue
        if not in_hunk or raw_line.startswith("---") or raw_line.startswith("+++"):
            continue
        if raw_line.startswith("-"):
            deleted_lines.append(current_line)
            current_line += 1
            continue
        if raw_line.startswith("+"):
            continue
        current_line += 1
    return deleted_lines


def group_contiguous_numbers(numbers: List[int]) -> List[Tuple[int, int]]:
    if not numbers:
        return []
    ordered = sorted(set(numbers))
    ranges: List[Tuple[int, int]] = []
    start = ordered[0]
    end = ordered[0]
    for number in ordered[1:]:
        if number == end + 1:
            end = number
            continue
        ranges.append((start, end))
        start = number
        end = number
    ranges.append((start, end))
    return ranges


def load_diff_files(
    repo_path: Path,
    snapshot_dir: Path,
    base_commit: str,
    commit_id: str,
) -> List[DiffFile]:
    diff_files: List[DiffFile] = []
    for status, old_path, new_path in list_changed_code_files(repo_path, base_commit, commit_id):
        patch = get_file_patch(repo_path, base_commit, commit_id, old_path, new_path)
        if not patch.strip():
            continue
        snapshot_path = snapshot_dir / new_path
        content = snapshot_path.read_text(encoding="utf-8", errors="ignore") if snapshot_path.exists() else ""
        diff_files.append(
            DiffFile(
                old_path=old_path,
                file_path=new_path,
                change_type=status,
                language=detect_language(new_path),
                patch=patch,
                content=content or _safe_show(repo_path, commit_id, new_path),
                previous_content=_safe_show(repo_path, base_commit, old_path),
                added_lines=parse_added_lines(patch),
                deleted_lines=parse_deleted_lines(patch),
                snapshot_path=str(snapshot_path),
            )
        )
    return diff_files


def _walk_tree_sitter_context(file_path: str, language: str, content: str) -> Optional[AstFileContext]:
    adapter = get_adapter(language)
    if adapter is None:
        return None
    return adapter.parse_context(file_path, content)


def parse_ast_context(diff_file: DiffFile) -> AstFileContext:
    parsed = _walk_tree_sitter_context(diff_file.file_path, diff_file.language, diff_file.content)
    if parsed is None:
        # CMake、proto 等非 tree-sitter language pack 内置语言：无 AST，按顶层连续行聚合成 block
        return AstFileContext(
            parser_backend=f"unsupported:{diff_file.language}",
            functions=[],
            classes=[],
            top_level_ranges=[],
            callsites=[],
        )
    return parsed


def _find_smallest_scope(
    scopes: List[ScopeRange],
    start_line: int,
    end_line: int,
) -> Optional[ScopeRange]:
    matches = [
        scope
        for scope in scopes
        if scope.start_line <= start_line and scope.end_line >= end_line
    ]
    if not matches:
        return None
    return min(matches, key=lambda item: item.end_line - item.start_line)


def _calc_context_padding(changed_line_count: int) -> int:
    if changed_line_count >= 5:
        multiplier = 4
    elif changed_line_count in (1, 2):
        multiplier = 10
    elif changed_line_count == 3:
        multiplier = 8
    else:
        multiplier = 6
    return max(4, multiplier * max(1, changed_line_count) // 2)


def _merge_ranges(ranges: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    if not ranges:
        return []
    ordered = sorted(ranges)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end + 1:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _render_snippet(
    content: str,
    start_line: int,
    end_line: int,
    added_lines: List[int],
    added_only: bool = False,
) -> str:
    lines = content.splitlines()
    if not lines:
        return ""
    start_line = max(1, start_line)
    end_line = min(len(lines), end_line)
    added = set(added_lines)
    rendered = []
    for line_no in range(start_line, end_line + 1):
        if added_only and line_no not in added:
            continue
        marker = "+" if line_no in added else " "
        rendered.append(f"{line_no:>5} {marker} {lines[line_no - 1]}")
    return "\n".join(rendered)


def _build_block(
    diff_file: DiffFile,
    ast_context: AstFileContext,
    scope: Optional[ScopeRange],
    start_line: int,
    end_line: int,
    block_index: int,
) -> ReviewBlock:
    enclosing_class = _find_smallest_scope(ast_context.classes, start_line, end_line)
    added_lines = [
        line for line in diff_file.added_lines if start_line <= line <= end_line
    ]
    adapter = get_adapter(diff_file.language)
    if adapter is None:
        adapter = get_adapter("cpp")
    assert adapter is not None
    ast_summary = adapter.build_block_ast_summary(
        ast_context,
        scope,
        enclosing_class,
        start_line,
        end_line,
        added_lines,
        content=diff_file.content,
    )
    call_names = list(ast_summary.get("calls", []))
    symbols = sorted(
        {
            symbol
            for symbol in call_names + ([scope.name] if scope and scope.name else [])
            if symbol and symbol != "<anonymous>"
        }
    )
    scope_kind = scope.kind if scope else "top_level"
    scope_name = scope.name if scope else "<top-level>"
    block_id = f"{diff_file.file_path}#{block_index}"
    snippet = _render_snippet(diff_file.content, start_line, end_line, added_lines)
    added_only_snippet = _render_snippet(
        diff_file.content,
        start_line,
        end_line,
        added_lines,
        added_only=True,
    )
    return ReviewBlock(
        block_id=block_id,
        file_path=diff_file.file_path,
        language=diff_file.language,
        scope_kind=scope_kind,
        scope_name=scope_name,
        start_line=start_line,
        end_line=end_line,
        added_lines=added_lines,
        diff_text=snippet,
        snippet=snippet,
        added_only_snippet=added_only_snippet,
        ast_summary=ast_summary,
        symbols=symbols,
    )


def _build_scope_ranges(
    scope: ScopeRange,
    changed_ranges: List[Tuple[int, int]],
) -> List[Tuple[int, int]]:
    changed_line_count = sum(end - start + 1 for start, end in changed_ranges)
    scope_length = scope.end_line - scope.start_line + 1
    if scope_length <= 80 or scope_length <= changed_line_count * 4:
        return [(scope.start_line, scope.end_line)]
    expanded = []
    for start, end in changed_ranges:
        padding = _calc_context_padding(end - start + 1)
        expanded.append(
            (
                max(scope.start_line, start - padding),
                min(scope.end_line, end + padding),
            )
        )
    return _merge_ranges(expanded)


def build_review_blocks(
    diff_files: List[DiffFile],
) -> Tuple[List[ReviewBlock], Dict[str, AstFileContext], List[str]]:
    review_blocks: List[ReviewBlock] = []
    ast_contexts: Dict[str, AstFileContext] = {}
    warnings: List[str] = []

    for diff_file in diff_files:
        ast_context = parse_ast_context(diff_file)
        ast_contexts[diff_file.file_path] = ast_context

        added_ranges = group_contiguous_numbers(diff_file.added_lines)
        if not added_ranges:
            continue

        by_scope: Dict[Tuple[str, str, int, int], List[Tuple[int, int]]] = {}
        top_level_ranges: List[Tuple[int, int]] = []
        for start_line, end_line in added_ranges:
            scope = _find_smallest_scope(ast_context.functions, start_line, end_line)
            if scope is None:
                scope = _find_smallest_scope(ast_context.classes, start_line, end_line)
            if scope is None:
                top_level_ranges.append((start_line, end_line))
                continue
            key = (scope.kind, scope.name, scope.start_line, scope.end_line)
            by_scope.setdefault(key, []).append((start_line, end_line))

        block_index = 0
        for _, scope_ranges in by_scope.items():
            scope = _find_smallest_scope(
                ast_context.functions + ast_context.classes,
                scope_ranges[0][0],
                scope_ranges[0][1],
            )
            assert scope is not None
            for start_line, end_line in _build_scope_ranges(scope, _merge_ranges(scope_ranges)):
                block_index += 1
                review_blocks.append(
                    _build_block(diff_file, ast_context, scope, start_line, end_line, block_index)
                )

        for start_line, end_line in _merge_ranges(top_level_ranges):
            padding = _calc_context_padding(end_line - start_line + 1)
            block_index += 1
            review_blocks.append(
                _build_block(
                    diff_file,
                    ast_context,
                    None,
                    max(1, start_line - padding),
                    min(len(diff_file.content.splitlines()), end_line + padding),
                    block_index,
                )
            )

    review_blocks.sort(key=lambda item: (item.file_path, item.start_line, item.end_line))
    return review_blocks, ast_contexts, warnings
