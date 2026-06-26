import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from models import RuleSelection


def _to_string_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError(f"expected string list, got {type(value).__name__}")


def _dedupe(items: List[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return ordered


@dataclass
class PathRuleConfig:
    name: str = ""
    paths: List[str] = field(default_factory=list)
    max_rules_per_block: int = 0


@dataclass
class BusinessDomainConfig:
    domain: str
    subdomains: List[str] = field(default_factory=list)


@dataclass
class ReviewRoleConfig:
    role_id: str
    title: str = ""
    objective: str = ""
    risk_focus: List[str] = field(default_factory=list)
    required_probe_questions: List[str] = field(default_factory=list)
    max_suspicions_per_block: int = 3

    def to_target_dict(self) -> Dict[str, Any]:
        return {
            "role_id": self.role_id,
            "title": self.title,
            "objective": self.objective,
            "risk_focus": list(self.risk_focus),
            "required_probe_questions": list(self.required_probe_questions),
            "max_suspicions_per_block": self.max_suspicions_per_block,
        }


def default_review_roles() -> List[ReviewRoleConfig]:
    return [
        ReviewRoleConfig(
            role_id="bug_behavior",
            title="Bug / 行为风险审查",
            objective=(
                "发现锚定在新增代码行上的行为变化类 Bug。"
                "当判断依赖调用方、被调方、字段、锁、配置、协议或状态上下文时，"
                "必须使用 rg 在已物化的 commit snapshot 中补充取证。"
            ),
            risk_focus=[
                "被新增调用隐藏的副作用",
                "调用方 / 被调方之间的锁、等待、阻塞交互",
                "状态、计数器和数据一致性",
                "配置默认值、开关语义和灰度发布行为",
                "协议、缓存、数据库和持久化兼容性",
                "owner / uid / gid / status 等产品语义字段",
            ],
            required_probe_questions=[
                "新增调用是否会执行加锁、等待、阻塞、RPC、DB、缓存、MQ、回调或全局状态访问？",
                "已有调用方是否可能在持锁状态下进入变更范围，或依赖原有副作用边界？",
                "新增条件、配置开关或默认值是否改变了旧逻辑、默认路径或错误路径行为？",
            ],
        )
    ]


@dataclass
class ReviewConfig:
    config_path: str
    max_rules_per_block: int = 20
    parallel_review_threshold: int = 200
    graph_query_budget_per_block: int = 8
    evidence_rounds_per_suspicion: int = 2
    business_domains: List[BusinessDomainConfig] = field(default_factory=list)
    review_roles: List[ReviewRoleConfig] = field(default_factory=default_review_roles)
    path_rules: List[PathRuleConfig] = field(default_factory=list)


def discover_review_config(repo_path: Path, config_path: Optional[str] = None) -> Path:
    """Find review_config.yaml at the repo root (legacy entry point)."""
    if config_path:
        path = Path(config_path).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"review config not found: {path}")
        return path
    for candidate_name in ("review_config.yaml", "review_config.yml"):
        candidate = repo_path / candidate_name
        if candidate.exists():
            return candidate.resolve()
    raise FileNotFoundError(
        f"review_config.yaml not found under {repo_path}. "
        "Pass --review-config or create review_config.yaml in repo root."
    )


def discover_nearest_review_config(
    repo_path: Path,
    file_path: str,
    override_config_path: Optional[str] = None,
) -> Optional[Path]:
    """Walk up from *file_path*'s directory to the repo root, returning the
    nearest ``review_config.yaml``.  This supports mono-repo layouts where each
    micro-service keeps its own config, e.g.::

        live_imserver/
        └── imserver/server_im/audit_result_front_live/
            └── review_config.yaml          (service-level, takes priority)

    If *override_config_path* is given (``--review-config``), it wins
    unconditionally.

    Returns ``None`` if no config file is found (caller should use defaults).
    """
    if override_config_path:
        path = Path(override_config_path).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"review config not found: {path}")
        return path

    repo_resolved = repo_path.resolve()
    current = (repo_resolved / file_path).parent
    while True:
        for candidate_name in ("review_config.yaml", "review_config.yml"):
            candidate = current / candidate_name
            if candidate.exists():
                return candidate.resolve()
        if current == repo_resolved:
            break
        parent = current.parent
        if parent == current:
            break
        current = parent

    return None  # Not found - caller should use default config


def create_default_review_config(repo_path: Path) -> ReviewConfig:
    """Create a default review config when no review_config.yaml is found."""
    return ReviewConfig(
        config_path="<default>",
        max_rules_per_block=20,
        parallel_review_threshold=200,
    )


def _parse_business_domains(raw: Any) -> List[BusinessDomainConfig]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise ValueError("business_domains must be a list")

    domains: List[BusinessDomainConfig] = []
    for item in raw:
        if isinstance(item, str):
            domain = item.strip()
            if domain:
                domains.append(BusinessDomainConfig(domain=domain, subdomains=[]))
            continue
        if not isinstance(item, dict):
            continue
        domain = str(item.get("domain") or item.get("name") or "").strip()
        if not domain:
            continue
        subdomains = _to_string_list(item.get("subdomains") or item.get("subdomain"))
        domains.append(
            BusinessDomainConfig(
                domain=domain,
                subdomains=_dedupe(subdomains),
            )
        )
    return domains


def _parse_review_roles(raw: Any) -> List[ReviewRoleConfig]:
    if raw is None:
        return default_review_roles()
    if raw == []:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if isinstance(raw, str):
        raw = [{"role_id": raw}]
    if not isinstance(raw, list):
        raise ValueError("review_roles must be a list")

    roles: List[ReviewRoleConfig] = []
    for item in raw:
        if isinstance(item, str):
            item = {"role_id": item}
        if not isinstance(item, dict):
            continue
        role_id = str(item.get("role_id") or item.get("id") or item.get("name") or "").strip()
        if not role_id:
            continue
        roles.append(
            ReviewRoleConfig(
                role_id=role_id,
                title=str(item.get("title") or role_id),
                objective=str(item.get("objective") or ""),
                risk_focus=_to_string_list(item.get("risk_focus")),
                required_probe_questions=_to_string_list(
                    item.get("required_probe_questions") or item.get("probe_questions")
                ),
                max_suspicions_per_block=int(item.get("max_suspicions_per_block") or 3),
            )
        )
    return roles


def load_review_config(repo_path: Path, config_path: Optional[str] = None) -> ReviewConfig:
    path = discover_review_config(repo_path, config_path)
    if path is None:
        return create_default_review_config(repo_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    defaults: Dict[str, Any] = dict(raw.get("defaults") or {})
    for field_name in ("max_rules_per_block",):
        if field_name in raw and field_name not in defaults:
            defaults[field_name] = raw[field_name]

    resolved = ReviewConfig(
        config_path=str(path),
        max_rules_per_block=int(defaults.get("max_rules_per_block") or 20),
        parallel_review_threshold=int(raw.get("parallel_review_threshold") or 200),
        graph_query_budget_per_block=int(raw.get("graph_query_budget_per_block") or 8),
        evidence_rounds_per_suspicion=int(raw.get("evidence_rounds_per_suspicion") or 2),
        business_domains=_parse_business_domains(
            raw.get("business_domains") or raw.get("domains")
        ),
        review_roles=_parse_review_roles(raw.get("review_roles")),
    )
    for item in raw.get("path_rules") or []:
        resolved.path_rules.append(
            PathRuleConfig(
                name=str(item.get("name") or ""),
                paths=_dedupe(_to_string_list(item.get("paths"))),
                max_rules_per_block=int(item.get("max_rules_per_block") or 0),
            )
        )
    return resolved


def resolve_rule_selection(
    config: ReviewConfig,
    file_path: str,
    block_id: str,
) -> RuleSelection:
    normalized_path = file_path.replace("\\", "/")
    matched_path_rules: List[str] = []
    max_rules_per_block = config.max_rules_per_block

    for path_rule in config.path_rules:
        if not path_rule.paths:
            continue
        if any(fnmatch.fnmatch(normalized_path, pattern) for pattern in path_rule.paths):
            matched_path_rules.append(path_rule.name or ",".join(path_rule.paths))
            if path_rule.max_rules_per_block > 0:
                max_rules_per_block = path_rule.max_rules_per_block

    selection = RuleSelection(
        block_id=block_id,
        file_path=normalized_path,
        matched_path_rules=matched_path_rules,
        max_rules_per_block=max_rules_per_block,
    )
    return selection
