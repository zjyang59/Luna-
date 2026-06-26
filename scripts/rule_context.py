import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Sequence

import yaml


DEFAULT_RULE_CONFIG_NAMES = (
    ".luna.yaml",
    ".luna.yml",
    ".vibe-review.yaml",
    ".vibe-review.yml",
)
DEFAULT_RULESET_REGISTRY_NAMES = (
    ".luna.rulesets.yaml",
    ".luna.rulesets.yml",
    ".vibe-review.rulesets.yaml",
    ".vibe-review.rulesets.yml",
)
DEFAULT_RULESET_CACHE_DIR = Path.home() / ".cache" / "luna" / "rulesets"


def _to_string_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError(f"expected string list, got {type(value).__name__}")


def _dedupe(items: Sequence[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _normalize_repo_path(file_path: str) -> str:
    return str(file_path or "").replace("\\", "/").lstrip("./")


def _resolve_path(path_text: str, base_dir: Path) -> Path:
    path = Path(str(path_text or "")).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


@dataclass
class ProjectRuleMapping:
    name: str
    paths: List[str] = field(default_factory=list)
    rulesets: List[str] = field(default_factory=list)


@dataclass
class ProjectReviewConfig:
    config_path: str = "<none>"
    defaults_rulesets: List[str] = field(default_factory=list)
    projects: List[ProjectRuleMapping] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class RulesetDefinition:
    name: str
    source: str = "local"
    path: str = ""
    repo: str = ""
    ref: str = ""
    local_path: str = ""
    rules_path: str = "yml"


@dataclass
class RulesetRegistry:
    registry_path: str = "<none>"
    rulesets: Dict[str, RulesetDefinition] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


@dataclass
class ProjectRuleContext:
    context_id: str
    project_name: str
    config_path: str
    matched_path_patterns: List[str] = field(default_factory=list)
    rulesets: List[str] = field(default_factory=list)
    rule_source_dirs: List[Path] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def discover_project_review_config(repo_path: Path, config_path: str = "") -> Path:
    repo = Path(repo_path).resolve()
    if config_path:
        path = _resolve_path(config_path, repo)
        if not path.exists():
            raise FileNotFoundError(f"vibe review config not found: {path}")
        return path
    for name in DEFAULT_RULE_CONFIG_NAMES:
        candidate = repo / name
        if candidate.exists():
            return candidate.resolve()
    return Path()


def discover_ruleset_registry(repo_path: Path, registry_path: str = "") -> Path:
    repo = Path(repo_path).resolve()
    if registry_path:
        path = _resolve_path(registry_path, repo)
        if not path.exists():
            raise FileNotFoundError(f"ruleset registry not found: {path}")
        return path
    for name in DEFAULT_RULESET_REGISTRY_NAMES:
        candidate = repo / name
        if candidate.exists():
            return candidate.resolve()
    return Path()


def load_project_review_config(repo_path: Path, config_path: str = "") -> ProjectReviewConfig:
    path = discover_project_review_config(repo_path, config_path)
    if not path:
        return ProjectReviewConfig(
            warnings=[
                "no .luna.yaml found; no ast-grep rulesets are enabled unless explicit rules are passed"
            ]
        )

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"vibe review config root must be a mapping: {path}")

    defaults = raw.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise ValueError(f"defaults must be a mapping: {path}")

    projects: List[ProjectRuleMapping] = []
    for index, item in enumerate(raw.get("projects") or []):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or f"project-{index + 1}").strip()
        paths = _dedupe(_to_string_list(item.get("paths")))
        rulesets = _dedupe(_to_string_list(item.get("rulesets")))
        projects.append(ProjectRuleMapping(name=name, paths=paths, rulesets=rulesets))

    return ProjectReviewConfig(
        config_path=str(path),
        defaults_rulesets=_dedupe(_to_string_list(defaults.get("rulesets"))),
        projects=projects,
    )


def load_ruleset_registry(repo_path: Path, registry_path: str = "") -> RulesetRegistry:
    path = discover_ruleset_registry(repo_path, registry_path)
    if not path:
        return RulesetRegistry(
            warnings=[
                "no .luna.rulesets.yaml found; ruleset names cannot resolve to rule directories"
            ]
        )

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"ruleset registry root must be a mapping: {path}")

    rulesets: Dict[str, RulesetDefinition] = {}
    for name, item in (raw.get("rulesets") or {}).items():
        if not isinstance(item, dict):
            continue
        ruleset_name = str(name).strip()
        if not ruleset_name:
            continue
        rulesets[ruleset_name] = RulesetDefinition(
            name=ruleset_name,
            source=str(item.get("source") or "local").strip() or "local",
            path=str(item.get("path") or "").strip(),
            repo=str(item.get("repo") or "").strip(),
            ref=str(item.get("ref") or "").strip(),
            local_path=str(item.get("local_path") or "").strip(),
            rules_path=str(item.get("rules_path") or "yml").strip() or "yml",
        )

    return RulesetRegistry(registry_path=str(path), rulesets=rulesets)


def _ruleset_base_path(
    definition: RulesetDefinition,
    registry: RulesetRegistry,
    cache_dir: Path,
) -> Path:
    registry_dir = Path(registry.registry_path).resolve().parent if registry.registry_path != "<none>" else Path.cwd()
    if definition.source == "local":
        return _resolve_path(definition.path or definition.local_path, registry_dir)
    if definition.local_path:
        return _resolve_path(definition.local_path, registry_dir)
    return cache_dir.expanduser().resolve() / definition.name


def resolve_ruleset_source_dirs(
    ruleset_names: Sequence[str],
    registry: RulesetRegistry,
    cache_dir: Path = DEFAULT_RULESET_CACHE_DIR,
) -> tuple[List[Path], List[str]]:
    warnings: List[str] = []
    source_dirs: List[Path] = []
    seen = set()
    cache_dir = Path(cache_dir).expanduser().resolve()

    for ruleset_name in _dedupe([str(item).strip() for item in ruleset_names if str(item).strip()]):
        definition = registry.rulesets.get(ruleset_name)
        if definition is None:
            warnings.append(f"ruleset not found in registry: {ruleset_name}")
            continue
        base_path = _ruleset_base_path(definition, registry, cache_dir)
        rule_dir = base_path
        if definition.source != "local" or not str(rule_dir).endswith(definition.rules_path):
            candidate = base_path / definition.rules_path
            if candidate.exists() or not base_path.exists():
                rule_dir = candidate
        rule_dir = rule_dir.expanduser().resolve()
        if not rule_dir.is_dir():
            warnings.append(f"ruleset {ruleset_name} rule directory not found: {rule_dir}")
            continue
        key = str(rule_dir)
        if key in seen:
            continue
        seen.add(key)
        source_dirs.append(rule_dir)

    return source_dirs, warnings


def resolve_project_rule_context(
    repo_path: Path,
    file_path: str,
    config: ProjectReviewConfig,
    registry: RulesetRegistry,
    cache_dir: Path = DEFAULT_RULESET_CACHE_DIR,
) -> ProjectRuleContext:
    normalized = _normalize_repo_path(file_path)
    matches: List[ProjectRuleMapping] = []
    for project in config.projects:
        if any(fnmatch.fnmatch(normalized, pattern) for pattern in project.paths):
            matches.append(project)

    if len(matches) > 1:
        names = ", ".join(project.name for project in matches)
        raise ValueError(f"multiple .luna.yaml projects match {normalized}: {names}")

    warnings = list(config.warnings) + list(registry.warnings)
    if matches:
        project = matches[0]
        project_name = project.name
        matched_patterns = list(project.paths)
        rulesets = list(project.rulesets)
    else:
        project_name = "<defaults>"
        matched_patterns = []
        rulesets = list(config.defaults_rulesets)
        if not rulesets:
            warnings.append(f"no project path matched {normalized} and defaults.rulesets is empty")

    source_dirs, resolve_warnings = resolve_ruleset_source_dirs(
        rulesets,
        registry,
        cache_dir=cache_dir,
    )
    warnings.extend(resolve_warnings)

    context_id = project_name
    if context_id == "<defaults>":
        context_id = "defaults"
    return ProjectRuleContext(
        context_id=context_id,
        project_name=project_name,
        config_path=config.config_path,
        matched_path_patterns=matched_patterns,
        rulesets=rulesets,
        rule_source_dirs=source_dirs,
        warnings=warnings,
    )
