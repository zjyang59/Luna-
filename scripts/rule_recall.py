from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

import yaml

from config import ReviewConfig
from language_adapters import known_path_language_names, normalize_language


@dataclass
class AstGrepRuleMeta:
    rule_id: str
    title: str = ""
    severity: str = "medium"
    kind: str = "pattern_context"
    category: str = "ast-grep"
    language: str = ""
    domain: str = ""
    subdomain: str = ""
    source_path: str = ""
    checks: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


def _normalize_checks(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    if isinstance(raw, str) and raw.strip():
        lines = [line.strip() for line in raw.splitlines()]
        checks = [line for line in lines if line]
        return checks or [raw.strip()]
    return []


def _normalize_doc(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, dict):
        if "id" in data and "rule" in data:
            return [data]
        if "rules" in data and isinstance(data["rules"], list):
            docs = []
            for item in data["rules"]:
                if isinstance(item, dict):
                    docs.append(item)
            return docs
    if isinstance(data, list):
        docs = []
        for item in data:
            if isinstance(item, dict):
                docs.append(item)
        return docs
    return []


def _normalize_language(value: Any) -> str:
    return normalize_language(str(value or ""))


_PATH_LANGUAGE_NAMES = known_path_language_names()


def _relative_rule_path(file_path: Path, root: Path) -> str:
    return str(file_path.resolve().relative_to(root.resolve())).replace("\\", "/")


def _infer_base_language_from_path(rel_path: str) -> str:
    parts = [part for part in rel_path.split("/") if part]
    if len(parts) >= 3 and parts[0] == "base":
        return _normalize_language(parts[1])
    return ""


def _infer_business_language_from_path(rel_path: str) -> str:
    parts = [part for part in rel_path.split("/") if part]
    if len(parts) >= 4 and parts[0] == "business":
        language = _normalize_language(parts[1])
        if language in _PATH_LANGUAGE_NAMES:
            return language
    return ""


def _infer_business_domain_from_path(rel_path: str) -> str:
    parts = [part for part in rel_path.split("/") if part]
    if len(parts) >= 4 and parts[0] == "business" and _infer_business_language_from_path(rel_path):
        return parts[2].strip()
    if len(parts) >= 3 and parts[0] == "business":
        return parts[1].strip()
    return ""


def _infer_business_subdomain_from_path(rel_path: str) -> str:
    parts = [part for part in rel_path.split("/") if part]
    if len(parts) >= 5 and parts[0] == "business" and _infer_business_language_from_path(rel_path):
        return parts[3].strip()
    if len(parts) >= 4 and parts[0] == "business" and not _infer_business_language_from_path(rel_path):
        return parts[2].strip()
    return ""


def _build_meta(rule_doc: Dict[str, Any], file_path: Path, root: Path) -> Optional[AstGrepRuleMeta]:
    rule_id = str(rule_doc.get("id", "")).strip()
    if not rule_id:
        return None
    rel_path = _relative_rule_path(file_path, root)
    metadata = dict(rule_doc.get("metadata") or {})
    message = str(rule_doc.get("message", "")).strip()
    title = (
        str(metadata.get("title", "")).strip()
        or message
        or rule_id
    )
    severity = str(metadata.get("severity") or rule_doc.get("severity") or "medium").strip()
    kind = str(metadata.get("kind") or "pattern_context").strip() or "pattern_context"
    category = str(metadata.get("category") or "ast-grep").strip() or "ast-grep"
    language = (
        _normalize_language(metadata.get("language") or rule_doc.get("language"))
        or _infer_base_language_from_path(rel_path)
        or _infer_business_language_from_path(rel_path)
    )
    domain = str(metadata.get("domain") or _infer_business_domain_from_path(rel_path)).strip()
    subdomain = str(metadata.get("subdomain") or _infer_business_subdomain_from_path(rel_path)).strip()
    checks = _normalize_checks(metadata.get("checks"))
    metadata.pop("required_context", None)
    return AstGrepRuleMeta(
        rule_id=rule_id,
        title=title,
        severity=severity,
        kind=kind,
        category=category,
        language=language,
        domain=domain,
        subdomain=subdomain,
        source_path=str(file_path.resolve()),
        checks=checks,
        metadata={
            **metadata,
            "relative_rule_path": rel_path,
        },
    )


def load_ast_grep_rule_catalog(rules_root: str) -> Dict[str, AstGrepRuleMeta]:
    root = Path(rules_root).expanduser().resolve()
    catalog: Dict[str, AstGrepRuleMeta] = {}
    if not root.exists():
        return catalog
    for file_path in sorted(root.rglob("*")):
        if file_path.suffix.lower() not in (".yml", ".yaml"):
            continue
        raw_docs = yaml.safe_load_all(file_path.read_text(encoding="utf-8"))
        for raw in raw_docs:
            for rule_doc in _normalize_doc(raw or {}):
                meta = _build_meta(rule_doc, file_path, root)
                if meta is None:
                    continue
                catalog[meta.rule_id] = meta
    return catalog


def load_ast_grep_rule_catalog_from_roots(
    rules_roots: Sequence[Path],
) -> Dict[str, AstGrepRuleMeta]:
    catalog: Dict[str, AstGrepRuleMeta] = {}
    seen = set()
    for rules_root in sorted((Path(item).expanduser().resolve() for item in rules_roots), key=str):
        key = str(rules_root)
        if key in seen:
            continue
        seen.add(key)
        catalog.update(load_ast_grep_rule_catalog(str(rules_root)))
    return catalog


def _is_base_rule(meta: AstGrepRuleMeta) -> bool:
    category = (meta.category or "").strip().lower()
    rel_path = str(meta.metadata.get("relative_rule_path") or "").replace("\\", "/")
    return category == "base" or (category != "business" and rel_path.startswith("base/"))


def _is_business_rule(meta: AstGrepRuleMeta) -> bool:
    category = (meta.category or "").strip().lower()
    rel_path = str(meta.metadata.get("relative_rule_path") or "").replace("\\", "/")
    return category == "business" or rel_path.startswith("business/")


def _business_scope_from_configs(
    configs: Sequence[ReviewConfig],
) -> Dict[str, set]:
    scope: Dict[str, set] = {}
    for config in configs:
        for item in getattr(config, "business_domains", []) or []:
            domain = (item.domain or "").strip()
            if not domain:
                continue
            scope.setdefault(domain, set()).update(item.subdomains or [])
    return scope


def _normalize_languages(languages: Sequence[str] = ()) -> Set[str]:
    return {
        language
        for language in (_normalize_language(item) for item in languages or [])
        if language and language != "unknown"
    }


def _rule_language_enabled(meta: AstGrepRuleMeta, languages: Set[str]) -> bool:
    if not languages:
        return True
    language = _normalize_language(meta.language)
    if not language:
        return True
    if language in languages:
        return True
    if language == "node" and languages.intersection({"javascript", "typescript"}):
        return True
    return False


def _business_rule_enabled(meta: AstGrepRuleMeta, scope: Dict[str, set]) -> bool:
    if not scope:
        return False
    domain = (meta.domain or "").strip()
    subdomain = (meta.subdomain or "").strip()
    if not domain or domain not in scope:
        return False
    allowed_subdomains = scope[domain]
    return not allowed_subdomains or subdomain in allowed_subdomains


def filter_ast_grep_rule_catalog(
    catalog: Dict[str, AstGrepRuleMeta],
    configs: Sequence[ReviewConfig],
    languages: Sequence[str] = (),
) -> Dict[str, AstGrepRuleMeta]:
    """Keep language-matching base rules plus selected business rules."""
    business_scope = _business_scope_from_configs(configs)
    selected_languages = _normalize_languages(languages)
    filtered: Dict[str, AstGrepRuleMeta] = {}
    for rule_id, meta in catalog.items():
        if not _rule_language_enabled(meta, selected_languages):
            continue
        if _is_base_rule(meta):
            filtered[rule_id] = meta
            continue
        if _is_business_rule(meta) and _business_rule_enabled(meta, business_scope):
            filtered[rule_id] = meta
    return filtered


def filter_ast_grep_rule_catalog_by_language(
    catalog: Dict[str, AstGrepRuleMeta],
    languages: Sequence[str] = (),
) -> Dict[str, AstGrepRuleMeta]:
    selected_languages = _normalize_languages(languages)
    return {
        rule_id: meta
        for rule_id, meta in catalog.items()
        if _rule_language_enabled(meta, selected_languages)
    }


# ---- ast-grep execution and rule matching ----

import json
import getpass
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from models import DiffFile, MatchedRule, ReviewBlock


@dataclass
class AstGrepHit:
    rule_id: str
    file_path: str
    start_line: int
    end_line: int
    lines: List[int] = field(default_factory=list)
    message: str = ""
    severity: str = ""
    raw: Dict = field(default_factory=dict)


@dataclass
class AstGrepScanCommand:
    cmd: List[str]
    cwd: Optional[Path] = None
    display_cmd: List[str] = field(default_factory=list)


DOCKER_AST_MOUNT = "/workspace"
DEFAULT_AST_CHECKER_IMAGE = "harbor.bigo.sg/compile/ast-checker:0.0.1"


def _safe_name(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip())
    return safe.strip("-") or "user"


def materialize_ast_grep_config_from_rule_dirs(
    rule_source_dirs: Sequence[Path],
    config_dir: Path,
) -> Tuple[Path, Path, List[str]]:
    config_dir = config_dir.resolve()
    if config_dir.exists():
        shutil.rmtree(config_dir)
    rules_dir = config_dir / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)

    copied_files: List[str] = []
    seen = set()
    unique_rule_dirs = []
    for source_dir in rule_source_dirs:
        resolved = Path(source_dir).expanduser().resolve()
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        unique_rule_dirs.append(resolved)

    for index, source_dir in enumerate(sorted(unique_rule_dirs, key=str), start=1):
        if not source_dir.is_dir():
            continue
        namespace = f"{index:03d}-{_safe_name(source_dir.parent.name or source_dir.name)}"
        for rule_file in sorted(source_dir.rglob("*")):
            if rule_file.suffix.lower() not in (".yml", ".yaml"):
                continue
            relative_path = rule_file.relative_to(source_dir)
            if any(part.lower() in {"test", "tests"} for part in relative_path.parts):
                continue
            destination = rules_dir / namespace / relative_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(rule_file, destination)
            copied_files.append(str(rule_file.resolve()))

    sgconfig_path = config_dir / "sgconfig.yml"
    sgconfig_path.write_text("ruleDirs:\n  - rules\n", encoding="utf-8")
    return sgconfig_path.resolve(), rules_dir.resolve(), copied_files


def default_docker_ast_root() -> Path:
    return default_docker_ast_host_root() / str(os.getpid())


def default_docker_ast_host_root() -> Path:
    return Path("/data") / _safe_name(getpass.getuser()) / "ast"


DOCKER_AST_ROOT = default_docker_ast_root()
DOCKER_AST_HOST_ROOT = default_docker_ast_host_root()


def _run_command(cmd: List[str], cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
    resolved_cmd = list(cmd)
    executable = shutil.which(resolved_cmd[0])
    if executable and resolved_cmd[0] in {"ast-grep", "sg"}:
        npm_bin = Path(executable).resolve().parent
        direct_exe = npm_bin / "node_modules" / "@ast-grep" / "cli" / f"{resolved_cmd[0]}.exe"
        if direct_exe.exists():
            executable = str(direct_exe)
    if executable:
        resolved_cmd[0] = executable
    proc = subprocess.run(
        resolved_cmd,
        text=False,
        capture_output=True,
        cwd=cwd,
        check=False,
    )
    return subprocess.CompletedProcess(
        cmd,
        proc.returncode,
        (proc.stdout or b"").decode("utf-8", errors="replace"),
        (proc.stderr or b"").decode("utf-8", errors="replace"),
    )


def _docker_cmd() -> List[str]:
    return ["sudo", "-n", "docker"]


def _is_linux() -> bool:
    return platform.system().lower() == "linux"


def _docker_container_inspect(container_name: str) -> Optional[Dict]:
    proc = _run_command([*_docker_cmd(), "inspect", container_name])
    if proc.returncode != 0:
        return None
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, list) or not payload:
        return None
    if not isinstance(payload[0], dict):
        return None
    return payload[0]


def _host_to_container_path(path: Path) -> str:
    resolved = str(path.resolve())
    root = str(DOCKER_AST_HOST_ROOT.resolve())
    if resolved == root:
        return DOCKER_AST_MOUNT
    if resolved.startswith(root + "/"):
        suffix = resolved[len(root):]
        return DOCKER_AST_MOUNT + suffix
    raise RuntimeError(
        f"path {resolved} is outside docker ast host mount root {root}; stage it under {root} first"
    )


def _docker_container_exists(container_name: str) -> bool:
    return _docker_container_inspect(container_name) is not None


def _docker_container_running(container_name: str) -> bool:
    info = _docker_container_inspect(container_name)
    if info is None:
        return False
    return bool(info.get("State", {}).get("Running"))


def _docker_container_has_host_mount(container_name: str) -> bool:
    info = _docker_container_inspect(container_name)
    if info is None:
        return False
    mounts = info.get("Mounts") or []
    expected_source = str(DOCKER_AST_HOST_ROOT.resolve())
    for item in mounts:
        if not isinstance(item, dict):
            continue
        if item.get("Destination") != DOCKER_AST_MOUNT:
            continue
        source = str(item.get("Source") or "")
        try:
            source = str(Path(source).resolve())
        except OSError:
            pass
        if source == expected_source:
            return True
    return False


def _docker_container_thread_runtime_ok(container_name: str) -> bool:
    info = _docker_container_inspect(container_name)
    if info is None:
        return False
    security_opts = info.get("HostConfig", {}).get("SecurityOpt") or []
    return "seccomp=unconfined" in security_opts


def _create_docker_ast_checker(container_name: str, image: str) -> None:
    image = (image or "").strip() or DEFAULT_AST_CHECKER_IMAGE
    DOCKER_AST_HOST_ROOT.mkdir(parents=True, exist_ok=True)
    pull_cmd = [*_docker_cmd(), "pull", image]
    pull_proc = _run_command(pull_cmd)
    if pull_proc.returncode != 0:
        raise RuntimeError(
            "failed to pull ast-checker docker image:\n"
            f"command: {' '.join(pull_cmd)}\n"
            f"stdout: {(pull_proc.stdout or '').strip()}\n"
            f"stderr: {pull_proc.stderr.strip()}"
        )
    create_cmd = [
        *_docker_cmd(),
        "run",
        "-d",
        "--name",
        container_name,
        "--security-opt",
        "seccomp=unconfined",
        "--pids-limit=-1",
        "--label",
        "cr-master.ast-grep-runner=true",
        "-v",
        f"{DOCKER_AST_HOST_ROOT}:{DOCKER_AST_MOUNT}:rw",
        "-w",
        DOCKER_AST_MOUNT,
        image,
        "tail",
        "-f",
        "/dev/null",
    ]
    proc = _run_command(create_cmd)
    if proc.returncode != 0:
        raise RuntimeError(
            "failed to create ast-checker docker container:\n"
            f"command: {' '.join(create_cmd)}\n"
            f"stderr: {proc.stderr.strip()}"
        )


def _remove_docker_ast_checker(container_name: str) -> None:
    proc = _run_command([*_docker_cmd(), "rm", "-f", container_name])
    if proc.returncode != 0:
        raise RuntimeError(
            f"failed to remove incompatible ast-checker container {container_name}: "
            f"{proc.stderr.strip()}"
        )


def _ensure_docker_ast_checker(
    container_name: str,
    image: str,
    ast_grep_version: str,
    warnings: List[str],
) -> None:
    if not _is_linux():
        raise RuntimeError("Docker ast-grep runner is only supported on Linux; use the local ast-grep runner")

    docker_probe = _run_command([*_docker_cmd(), "version"])
    if docker_probe.returncode != 0:
        raise RuntimeError(
            "sudo docker is not available for ast-grep runner:\n"
            f"{docker_probe.stderr.strip()}"
        )

    image = (image or "").strip() or DEFAULT_AST_CHECKER_IMAGE

    if not _docker_container_exists(container_name):
        _create_docker_ast_checker(container_name, image)
        warnings.append(f"created docker ast-grep container: {container_name} ({image})")
    else:
        if not _docker_container_has_host_mount(container_name):
            raise RuntimeError(
                f"docker container {container_name} exists but does not mount {DOCKER_AST_HOST_ROOT} at {DOCKER_AST_MOUNT}. "
                "Remove/recreate it or choose another --ast-checker-container name."
            )
        if not _docker_container_thread_runtime_ok(container_name):
            _remove_docker_ast_checker(container_name)
            _create_docker_ast_checker(container_name, image)
            warnings.append(
                f"recreated docker ast-grep container with seccomp=unconfined: {container_name} ({image})"
            )

    if not _docker_container_running(container_name):
        if not _docker_container_exists(container_name):
            raise RuntimeError(
                f"failed to materialize ast-checker docker container: {container_name} ({image})"
            )
        proc = _run_command([*_docker_cmd(), "start", container_name])
        if proc.returncode != 0:
            raise RuntimeError(
                f"failed to start ast-checker docker container {container_name}: "
                f"{proc.stderr.strip()}"
            )
        warnings.append(f"started docker ast-grep container: {container_name}")

    if not _docker_container_has_host_mount(container_name):
        raise RuntimeError(
            f"docker container {container_name} exists but does not mount {DOCKER_AST_HOST_ROOT} at {DOCKER_AST_MOUNT}. "
            "Remove/recreate it or choose another --ast-checker-container name."
        )

    version_proc = _run_command([
        *_docker_cmd(),
        "exec",
        container_name,
        "sh",
        "-lc",
        "command -v ast-grep >/dev/null 2>&1 && ast-grep --version",
    ])
    version_output = (version_proc.stdout or "") + (version_proc.stderr or "")
    if version_proc.returncode == 0 and f"ast-grep {ast_grep_version}" in version_output:
        _ensure_docker_ripgrep(container_name, warnings)
        return

    install_cmd = [
        *_docker_cmd(),
        "exec",
        container_name,
        "sh",
        "-lc",
        f"npm install -g @ast-grep/cli@{ast_grep_version} && ast-grep --version",
    ]
    proc = _run_command(install_cmd)
    if proc.returncode != 0:
        raise RuntimeError(
            "failed to install ast-grep in docker container:\n"
            f"command: {' '.join(install_cmd)}\n"
            f"stdout: {(proc.stdout or '').strip()}\n"
            f"stderr: {proc.stderr.strip()}"
        )
    warnings.append(
        f"installed ast-grep {ast_grep_version} in docker container: {container_name}"
    )
    _ensure_docker_ripgrep(container_name, warnings)


def _ensure_docker_ripgrep(container_name: str, warnings: List[str]) -> None:
    version_proc = _run_command([
        *_docker_cmd(),
        "exec",
        container_name,
        "sh",
        "-lc",
        "rg --version",
    ])
    version_output = (version_proc.stdout or "") + "\n" + (version_proc.stderr or "")
    if "ripgrep" in version_output.lower():
        return

    install_cmd = [
        *_docker_cmd(),
        "exec",
        container_name,
        "sh",
        "-lc",
        "apt-get update && apt-get install -y --no-install-recommends ripgrep && rm -rf /var/lib/apt/lists/* && rg --version",
    ]
    proc = _run_command(install_cmd)
    install_output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0 or "ripgrep" not in install_output.lower():
        raise RuntimeError(
            "failed to install ripgrep in docker container:\n"
            f"command: {' '.join(install_cmd)}\n"
            f"stdout: {(proc.stdout or '').strip()}\n"
            f"stderr: {proc.stderr.strip()}"
        )
    warnings.append(f"installed ripgrep in docker container: {container_name}")


def _ensure_local_ast_grep(ast_grep_version: str, warnings: List[str]) -> None:
    try:
        version_proc = _run_command(["ast-grep", "--version"])
    except FileNotFoundError as exc:
        version_proc = subprocess.CompletedProcess(["ast-grep", "--version"], 127, "", str(exc))
    version_output = (version_proc.stdout or "") + "\n" + (version_proc.stderr or "")
    if version_proc.returncode == 0 and f"ast-grep {ast_grep_version}" in version_output:
        return

    install_cmd = ["npm", "install", "-g", f"@ast-grep/cli@{ast_grep_version}"]
    try:
        install_proc = _run_command(install_cmd)
    except FileNotFoundError as exc:
        install_proc = subprocess.CompletedProcess(install_cmd, 127, "", str(exc))
    if install_proc.returncode != 0:
        raise RuntimeError(
            "failed to install local ast-grep:\n"
            f"command: {' '.join(install_cmd)}\n"
            f"stdout: {(install_proc.stdout or '').strip()}\n"
            f"stderr: {(install_proc.stderr or '').strip()}"
        )

    try:
        verify_proc = _run_command(["ast-grep", "--version"])
    except FileNotFoundError as exc:
        verify_proc = subprocess.CompletedProcess(["ast-grep", "--version"], 127, "", str(exc))
    verify_output = (verify_proc.stdout or "") + "\n" + (verify_proc.stderr or "")
    if verify_proc.returncode != 0 or f"ast-grep {ast_grep_version}" not in verify_output:
        raise RuntimeError(
            "failed to verify local ast-grep installation:\n"
            f"stdout: {(verify_proc.stdout or '').strip()}\n"
            f"stderr: {(verify_proc.stderr or '').strip()}"
        )
    warnings.append(f"installed local ast-grep {ast_grep_version}")


def _stage_full_snapshot_for_docker(snapshot_root: Path) -> Path:
    workspace_root = DOCKER_AST_ROOT / "context-snapshots" / _safe_relpath(snapshot_root)
    if workspace_root.exists():
        shutil.rmtree(workspace_root)
    shutil.copytree(snapshot_root.resolve(), workspace_root, symlinks=True)
    return workspace_root.resolve()


def build_rg_snapshot_search_config(
    snapshot_root: Path,
    runner: str = "auto",
    docker_container: str = "ast-checker",
    docker_image: str = "",
    docker_ast_grep_version: str = "0.42.1",
    warnings: Optional[List[str]] = None,
) -> Dict[str, object]:
    warnings = warnings if warnings is not None else []
    runner = (runner or "auto").lower()
    resolved_snapshot_root = snapshot_root.resolve()

    if runner in {"auto", "rg", "local"}:
        rg_path = shutil.which("rg")
        if rg_path:
            return {
                "enabled": True,
                "execution": "local",
                "tool": "rg",
                "degraded": False,
                "snapshot_root": str(resolved_snapshot_root),
                "command": [rg_path, "-n", "<pattern>", "."],
                "command_template": f"cd {resolved_snapshot_root} && {rg_path} -n '<pattern>' .",
            }
        if runner == "rg":
            warnings.append("host rg is unavailable; falling back to grep for context snapshot search")
        else:
            warnings.append("host rg is unavailable; using degraded grep context snapshot search")
        return {
            "enabled": True,
            "execution": "local",
            "tool": "grep",
            "degraded": True,
            "degraded_reason": "host rg unavailable",
            "snapshot_root": str(resolved_snapshot_root),
            "command": ["grep", "-RIn", "<pattern>", "."],
            "command_template": f"cd {resolved_snapshot_root} && grep -RIn '<pattern>' .",
        }

    if runner == "grep":
        return {
            "enabled": True,
            "execution": "local",
            "tool": "grep",
            "degraded": True,
            "degraded_reason": "grep selected explicitly",
            "snapshot_root": str(resolved_snapshot_root),
            "command": ["grep", "-RIn", "<pattern>", "."],
            "command_template": f"cd {resolved_snapshot_root} && grep -RIn '<pattern>' .",
        }

    if runner == "docker":
        warnings.append(
            "context-search-runner=docker is deprecated; using host rg/grep to avoid full snapshot staging"
        )
        return build_rg_snapshot_search_config(
            snapshot_root,
            runner="auto",
            docker_container=docker_container,
            docker_image=docker_image,
            docker_ast_grep_version=docker_ast_grep_version,
            warnings=warnings,
        )

    raise ValueError(f"unsupported context search runner: {runner}")


def _parse_lines(record: Dict) -> Tuple[int, int]:
    start = record.get("range", {}).get("start", {})
    end = record.get("range", {}).get("end", {})
    start_line = int(start.get("line", 0)) + 1
    end_line = int(end.get("line", start.get("line", 0))) + 1
    if end_line < start_line:
        end_line = start_line
    return start_line, end_line


def _iter_json_stream(stdout: str) -> List[Dict]:
    rows: List[Dict] = []
    for raw_line in stdout.splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            parsed = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows


def _safe_relpath(path: Path) -> str:
    name = path.name or "root"
    return f"{name}-{abs(hash(str(path.resolve()))) & 0xffffffff:08x}"


def _prepare_docker_scan_workspace(
    snapshot_root: Path,
    sgconfig_path: Path,
    changed_files: Sequence[DiffFile],
) -> Tuple[Path, Path, Dict[str, Path], Dict[str, str]]:
    workspace_root = DOCKER_AST_ROOT / "workspaces" / _safe_relpath(snapshot_root)
    if workspace_root.exists():
        shutil.rmtree(workspace_root)
    workspace_root.mkdir(parents=True, exist_ok=True)

    snapshot_stage = workspace_root / "snapshot"
    snapshot_stage.mkdir(parents=True, exist_ok=True)
    staged_files: Dict[str, Path] = {}
    staged_file_map: Dict[str, str] = {}
    for diff_file in changed_files:
        src = Path(diff_file.snapshot_path).resolve()
        rel = Path(diff_file.file_path)
        dst = snapshot_stage / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        staged_files[str(src)] = dst.resolve()
        staged_file_map[_host_to_container_path(dst.resolve())] = diff_file.file_path

    config_src_dir = sgconfig_path.resolve().parent
    config_stage = workspace_root / "ast-grep-config"
    if config_stage.exists():
        shutil.rmtree(config_stage)
    shutil.copytree(config_src_dir, config_stage)
    staged_sgconfig = config_stage / sgconfig_path.name
    return workspace_root, staged_sgconfig.resolve(), staged_files, staged_file_map


def _build_scan_commands(
    runner: str,
    snapshot_root: Path,
    sgconfig_path: Path,
    file_args: List[str],
    changed_files: Sequence[DiffFile],
    warnings: List[str],
    docker_container: str,
    docker_image: str,
    docker_ast_grep_version: str,
    docker_file_map: Dict[str, str],
    rule_filter_regex: str = "",
) -> List[AstGrepScanCommand]:
    runner = (runner or "docker").lower()
    if runner == "local":
        _ensure_local_ast_grep(docker_ast_grep_version, warnings)
        local_base = [
            "ast-grep",
            "scan",
            "--config",
            str(sgconfig_path.resolve()),
            "--json=stream",
            "--threads",
            "1",
        ]
        if rule_filter_regex:
            local_base.extend(["--filter", rule_filter_regex])
        return [
            AstGrepScanCommand(
                cmd=[*local_base, "--include-metadata", *file_args],
            ),
            AstGrepScanCommand(
                cmd=[*local_base, *file_args],
            ),
        ]
    if runner != "docker":
        raise ValueError(f"unsupported ast-grep runner: {runner}")

    _ensure_docker_ast_checker(
        docker_container,
        docker_image,
        docker_ast_grep_version,
        warnings,
    )
    docker_workspace_root, docker_sgconfig_path, staged_files, staged_file_map = _prepare_docker_scan_workspace(
        snapshot_root,
        sgconfig_path,
        changed_files,
    )
    docker_file_map.update(staged_file_map)
    docker_base = [
        *_docker_cmd(),
        "exec",
        "-w",
        _host_to_container_path(docker_workspace_root / "snapshot"),
        docker_container,
        "ast-grep",
        "scan",
        "--config",
        _host_to_container_path(docker_sgconfig_path),
        "--json=stream",
        "--threads",
        "1",
    ]
    if rule_filter_regex:
        docker_base.extend(["--filter", rule_filter_regex])
    docker_file_args = [_host_to_container_path(staged_files[item]) for item in file_args]
    return [
        AstGrepScanCommand(
            cmd=[*docker_base, "--include-metadata", *docker_file_args],
        ),
        AstGrepScanCommand(
            cmd=[*docker_base, *docker_file_args],
        ),
    ]


def scan_ast_grep_hits(
    snapshot_root: Path,
    changed_files: Sequence[DiffFile],
    sgconfig_path: Path,
    runner: str = "docker",
    docker_container: str = "ast-checker",
    docker_image: str = "",
    docker_ast_grep_version: str = "0.42.1",
    rule_ids: Sequence[str] = (),
) -> Tuple[List[AstGrepHit], List[str]]:
    warnings: List[str] = []
    runner = (runner or "docker").lower()
    if runner not in ("docker", "local"):
        raise ValueError(f"unsupported ast-grep runner: {runner}")
    if not changed_files:
        return [], warnings
    if not sgconfig_path.exists():
        warnings.append(f"ast-grep config not found: {sgconfig_path}")
        return [], warnings

    file_args: List[str] = []
    file_map: Dict[str, DiffFile] = {}
    for diff_file in changed_files:
        snapshot_path = Path(diff_file.snapshot_path)
        if not snapshot_path.exists():
            warnings.append(f"ast-grep skipped missing snapshot file: {diff_file.file_path}")
            continue
        host_path = str(snapshot_path.resolve())
        file_args.append(host_path)
        file_map[host_path] = diff_file
    if not file_args:
        return [], warnings

    rule_filter_regex = ""
    if rule_ids:
        rule_filter_regex = "^(%s)$" % "|".join(re.escape(rule_id) for rule_id in sorted(rule_ids))

    docker_file_map: Dict[str, str] = {}
    scan_commands = _build_scan_commands(
        runner,
        snapshot_root,
        sgconfig_path,
        file_args,
        changed_files,
        warnings,
        docker_container,
        docker_image,
        docker_ast_grep_version,
        docker_file_map,
        rule_filter_regex=rule_filter_regex,
    )
    if not scan_commands:
        raise RuntimeError(f"no ast-grep scan command available for runner: {runner}")

    proc = None
    scan_command = None
    stderr = ""
    stdout = ""
    for index, candidate in enumerate(scan_commands[:2]):
        proc = _run_command(candidate.cmd, candidate.cwd)
        scan_command = candidate
        stderr = (proc.stderr or "").strip()
        stdout = proc.stdout or ""
        if proc.returncode in (0, 1):
            if index == 1:
                warnings.append(
                    "ast-grep does not support --include-metadata; fell back to plain JSON output"
                )
            break
        joined_cmd = " ".join(candidate.cmd)
        unsupported_metadata = "--include-metadata" in joined_cmd and (
            "unexpected argument '--include-metadata'" in stderr
            or "Found argument '--include-metadata' which wasn't expected" in stderr
        )
        if unsupported_metadata:
            continue
        raise RuntimeError(
            "ast-grep scan failed:\n"
            f"command: {joined_cmd}\n"
            f"stderr: {stderr}"
        )

    assert proc is not None and scan_command is not None
    if proc.returncode not in (0, 1):
        raise RuntimeError(
            "ast-grep scan failed:\n"
            f"command: {' '.join(scan_command.cmd)}\n"
            f"stderr: {stderr}"
        )
    if stderr:
        warnings.append(f"ast-grep stderr: {stderr}")

    hits: List[AstGrepHit] = []
    for row in _iter_json_stream(stdout):
        file_name = str(row.get("file", "")).strip()
        if not file_name:
            continue
        staged_file_path = docker_file_map.get(file_name)
        if staged_file_path:
            diff_file = next((item for item in changed_files if item.file_path == staged_file_path), None)
            if diff_file is None:
                continue
        else:
            staged_file_path = docker_file_map.get(str(Path(file_name)))
            if staged_file_path:
                diff_file = next((item for item in changed_files if item.file_path == staged_file_path), None)
                if diff_file is None:
                    continue
            else:
                diff_file = None
        abs_path = Path(file_name).resolve()
        if diff_file is None:
            diff_file = file_map.get(str(abs_path))
        if diff_file is None:
            continue
        start_line, end_line = _parse_lines(row)
        lines = list(range(start_line, end_line + 1))
        rule_id = str(row.get("ruleId") or row.get("rule_id") or "").strip()
        if not rule_id:
            continue
        hits.append(
            AstGrepHit(
                rule_id=rule_id,
                file_path=diff_file.file_path,
                start_line=start_line,
                end_line=end_line,
                lines=lines,
                message=str(row.get("message", "")).strip(),
                severity=str(row.get("severity", "")).strip(),
                raw=row,
            )
        )
    return hits, warnings


def _hit_overlaps_added_lines(hit: AstGrepHit, added_lines: List[int]) -> List[int]:
    added = set(added_lines)
    return [line for line in hit.lines if line in added]


def build_block_matched_rules(
    review_blocks: Sequence[ReviewBlock],
    hits: Sequence[AstGrepHit],
    rule_catalog: Dict[str, AstGrepRuleMeta],
    top_k: int = 20,
) -> Dict[str, List[MatchedRule]]:
    hits_by_file: Dict[str, List[AstGrepHit]] = {}
    for hit in hits:
        hits_by_file.setdefault(hit.file_path, []).append(hit)

    block_matches: Dict[str, List[MatchedRule]] = {}
    for block in review_blocks:
        block_rules: List[MatchedRule] = []
        seen_rule_ids = set()
        for hit in hits_by_file.get(block.file_path, []):
            overlap_lines = _hit_overlaps_added_lines(hit, block.added_lines)
            if not overlap_lines:
                continue
            meta = rule_catalog.get(hit.rule_id)
            if hit.rule_id in seen_rule_ids:
                continue
            seen_rule_ids.add(hit.rule_id)
            matched_signals = [
                f"ast-grep:rule:{hit.rule_id}",
                f"ast-grep:lines:{overlap_lines[0]}-{overlap_lines[-1]}",
            ]
            if meta is None:
                block_rules.append(
                    MatchedRule(
                        rule_id=hit.rule_id,
                        title=hit.message or hit.rule_id,
                        kind="pattern_context",
                        severity=hit.severity or "medium",
                        category="ast-grep",
                        score=10.0 + len(overlap_lines),
                        confidence="high",
                        matched_signals=matched_signals,
                        checks=[],
                        source_path="",
                        match_tier="primary",
                    )
                )
                continue
            block_rules.append(
                MatchedRule(
                    rule_id=meta.rule_id,
                    title=meta.title,
                    kind=meta.kind,
                    severity=meta.severity,
                    category=meta.category,
                    score=10.0 + len(overlap_lines),
                    confidence="high",
                    language=meta.language,
                    matched_signals=matched_signals,
                    checks=meta.checks[:5],
                    domain=meta.domain,
                    subdomain=meta.subdomain,
                    source_path=meta.source_path,
                    match_tier="primary",
                )
            )
        block_rules.sort(key=lambda item: (-(item.score + item.relevance_score), -item.score, item.rule_id))
        block_matches[block.block_id] = block_rules[:top_k]
    return block_matches


def _hit_overlaps_function(hit: AstGrepHit, function_info: Dict) -> bool:
    if hit.file_path != function_info.get("file_path"):
        return False
    start = int(function_info.get("line_start") or 0)
    end = int(function_info.get("line_end") or 0)
    return start <= hit.start_line <= end or start <= hit.end_line <= end


def _graph_chain_signals(context: Dict) -> List[str]:
    signals: List[str] = []
    for chain in context.get("call_chains", [])[:3]:
        display = str(chain.get("display") or "").strip()
        if display:
            signals.append(f"graph-call-chain:{display}")
    return signals


def build_graph_expanded_matched_rules(
    review_blocks: Sequence[ReviewBlock],
    hits: Sequence[AstGrepHit],
    rule_catalog: Dict[str, AstGrepRuleMeta],
    graph_context_by_block: Dict[str, Dict],
    top_k: int = 20,
) -> Dict[str, List[MatchedRule]]:
    """Attach ast-grep hits in graph-expanded callees back to changed blocks.

    These matches are candidates because the rule did not necessarily hit the
    added line itself; it hit code reachable through an added call edge.
    """
    block_matches: Dict[str, List[MatchedRule]] = {}
    for block in review_blocks:
        context = graph_context_by_block.get(block.block_id) or {}
        functions = context.get("expanded_functions") or []
        block_rules: List[MatchedRule] = []
        seen_rule_ids = set()
        for hit in hits:
            if hit.rule_id in seen_rule_ids:
                continue
            matched_function = next(
                (item for item in functions if _hit_overlaps_function(hit, item)),
                None,
            )
            if matched_function is None:
                continue
            seen_rule_ids.add(hit.rule_id)
            meta = rule_catalog.get(hit.rule_id)
            matched_signals = [
                f"ast-grep:callee-rule:{hit.rule_id}",
                f"ast-grep:callee-file:{hit.file_path}",
                f"ast-grep:callee-lines:{hit.start_line}-{hit.end_line}",
                f"graph-callee:{matched_function.get('name', '')}",
                *_graph_chain_signals(context),
            ]
            if meta is None:
                block_rules.append(
                    MatchedRule(
                        rule_id=hit.rule_id,
                        title=hit.message or hit.rule_id,
                        kind="semantic_context",
                        severity=hit.severity or "medium",
                        category="ast-grep",
                        score=5.0 + len(hit.lines),
                        confidence="medium",
                        matched_signals=matched_signals,
                        checks=[],
                        source_path="",
                        match_tier="candidate",
                    )
                )
                continue
            block_rules.append(
                MatchedRule(
                    rule_id=meta.rule_id,
                    title=meta.title,
                    kind=meta.kind,
                    severity=meta.severity,
                    category=meta.category,
                    score=5.0 + len(hit.lines),
                    confidence="medium",
                    language=meta.language,
                    matched_signals=matched_signals,
                    checks=meta.checks[:5],
                    domain=meta.domain,
                    subdomain=meta.subdomain,
                    source_path=meta.source_path,
                    match_tier="candidate",
                    relevance_reasons=[
                        "rule hit is in a callee reached from an added call edge"
                    ],
                )
            )
        block_rules.sort(key=lambda item: (-(item.score + item.relevance_score), -item.score, item.rule_id))
        block_matches[block.block_id] = block_rules[:top_k]
    return block_matches



# ---- review-block rule recall ----

from typing import Dict, List, Sequence, Set

from models import MatchedRule, ReviewBlock


def build_recalled_rules(
    review_blocks: Sequence[ReviewBlock],
    ast_grep_hits: Sequence[AstGrepHit],
    ast_grep_catalog: Dict[str, AstGrepRuleMeta],
    graph_context_by_block: Dict[str, dict],
    top_k: int,
    allowed_rule_ids_by_block: Dict[str, Set[str]] = None,
) -> Dict[str, List[MatchedRule]]:
    matched_rules = build_block_matched_rules(
        review_blocks,
        ast_grep_hits,
        ast_grep_catalog,
        top_k=top_k,
    )
    if allowed_rule_ids_by_block:
        for block_id, block_rules in list(matched_rules.items()):
            allowed = allowed_rule_ids_by_block.get(block_id)
            if allowed is None:
                continue
            matched_rules[block_id] = [
                rule for rule in block_rules if rule.rule_id in allowed
            ]
    return matched_rules
