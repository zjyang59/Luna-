from dataclasses import InitVar, asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Rule:
    id: str
    title: str
    kind: str
    severity: str
    description: str = ""
    domain: str = ""
    subdomain: str = ""
    category: str = ""
    source_path: str = ""
    applies_to: Dict[str, Any] = field(default_factory=dict)
    checks: List[str] = field(default_factory=list)
    text_signals: List[str] = field(default_factory=list)
    ast_signals: List[str] = field(default_factory=list)
    type_signals: List[str] = field(default_factory=list)
    path_signals: List[str] = field(default_factory=list)
    entity_labels: List[str] = field(default_factory=list)
    false_positive_guards: List[str] = field(default_factory=list)
    handler: str = "default"

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Rule":
        return cls(**data)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CommitMetadata:
    commit_id: str
    base_commit: str
    author: str = ""
    author_email: str = ""
    date: str = ""
    subject: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DiffFile:
    old_path: str
    file_path: str
    change_type: str
    language: str
    patch: str
    content: str
    previous_content: str = ""
    added_lines: List[int] = field(default_factory=list)
    deleted_lines: List[int] = field(default_factory=list)
    snapshot_path: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ScopeRange:
    kind: str
    name: str
    start_line: int
    end_line: int
    signature: str = ""
    parent_name: str = ""
    params: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CallSite:
    symbol: str
    line: int
    expression: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AstFileContext:
    parser_backend: str
    functions: List[ScopeRange] = field(default_factory=list)
    classes: List[ScopeRange] = field(default_factory=list)
    top_level_ranges: List[ScopeRange] = field(default_factory=list)
    callsites: List[CallSite] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewBlock:
    block_id: str
    file_path: str
    language: str
    scope_kind: str
    scope_name: str
    start_line: int
    end_line: int
    added_lines: List[int]
    diff_text: str
    snippet: str
    added_only_snippet: str = ""
    ast_summary: Dict[str, Any] = field(default_factory=dict)
    symbols: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewAnchor:
    block_id: str
    file_path: str
    language: str
    scope_kind: str
    scope_name: str
    start_line: int
    end_line: int
    added_lines: List[int]
    added_calls: List[str] = field(default_factory=list)

    @classmethod
    def from_block(cls, block: ReviewBlock) -> "ReviewAnchor":
        return cls(
            block_id=block.block_id,
            file_path=block.file_path,
            language=block.language,
            scope_kind=block.scope_kind,
            scope_name=block.scope_name,
            start_line=block.start_line,
            end_line=block.end_line,
            added_lines=list(block.added_lines),
            added_calls=list(block.ast_summary.get("added_calls", [])),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewContext:
    block_id: str
    snippet: str
    added_only_snippet: str = ""
    scope_snippet: str = ""
    calls: List[str] = field(default_factory=list)
    symbols: List[str] = field(default_factory=list)
    enclosing_class: str = ""

    @classmethod
    def from_block(cls, block: ReviewBlock) -> "ReviewContext":
        return cls(
            block_id=block.block_id,
            snippet=block.snippet,
            added_only_snippet=block.added_only_snippet,
            scope_snippet=block.snippet,
            calls=list(block.ast_summary.get("calls", [])),
            symbols=list(block.symbols),
            enclosing_class=str(block.ast_summary.get("enclosing_class", "") or ""),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewEntry:
    block_id: str
    file_path: str
    language: str
    scope_kind: str
    scope_name: str
    start_line: int
    end_line: int
    added_lines: List[int]
    added_only_snippet: str = ""
    small_snippet: str = ""
    changed_symbols: List[str] = field(default_factory=list)
    added_calls: List[str] = field(default_factory=list)
    touched_fields: List[str] = field(default_factory=list)
    context_query_hints: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_block(cls, block: ReviewBlock) -> "ReviewEntry":
        added_calls = list(block.ast_summary.get("added_calls", []))
        ast_summary = block.ast_summary or {}
        changed_function = block.scope_name if block.scope_kind in ("function", "method", "constructor") else ""
        context_query_hints = {
            "changed_function": changed_function,
            "enclosing_class": str(ast_summary.get("enclosing_class", "") or ""),
            "qualified_scope_name": str(ast_summary.get("qualified_scope_name", "") or ""),
            "semantic_markers": list(ast_summary.get("semantic_markers", [])),
            "annotations": list(ast_summary.get("annotations", [])),
            "added_calls": added_calls,
            "symbols": list(block.symbols),
            "rg_queries": list(ast_summary.get("rg_queries", [])),
            "callee_queries": list(ast_summary.get("callee_queries", added_calls)),
            "config_queries": list(ast_summary.get("config_queries", [])),
            "test_queries": list(ast_summary.get("test_queries", [])),
            "preferred_backend": "rg_snapshot_search",
            "preferred_snapshot": True,
        }
        return cls(
            block_id=block.block_id,
            file_path=block.file_path,
            language=block.language,
            scope_kind=block.scope_kind,
            scope_name=block.scope_name,
            start_line=block.start_line,
            end_line=block.end_line,
            added_lines=list(block.added_lines),
            added_only_snippet=block.added_only_snippet,
            small_snippet=block.snippet,
            changed_symbols=list(block.symbols),
            added_calls=added_calls,
            touched_fields=list(ast_summary.get("touched_fields", [])),
            context_query_hints=context_query_hints,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewPlan:
    block_id: str
    line_count: int = 0
    parallel_review: bool = False

    @classmethod
    def from_block(
        cls,
        block: ReviewBlock,
        parallel_review_threshold: int = 200,
    ) -> "ReviewPlan":
        line_count = max(0, block.end_line - block.start_line + 1)
        return cls(
            block_id=block.block_id,
            line_count=line_count,
            parallel_review=line_count >= parallel_review_threshold,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewGroup:
    group_id: str
    title: str
    priority: str
    review_depth: str
    block_ids: List[str]
    merge_reason: str
    focus: List[str] = field(default_factory=list)
    language: str = ""
    files: List[str] = field(default_factory=list)
    matched_rule_count: int = 0
    added_lines_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MatchedRule:
    rule_id: str
    title: str
    kind: str
    severity: str
    category: str
    score: float
    confidence: str
    language: str = ""
    matched_signals: List[str] = field(default_factory=list)
    checks: List[str] = field(default_factory=list)
    domain: str = ""
    subdomain: str = ""
    source_path: str = ""
    match_tier: str = "primary"
    relevance_score: float = 0.0
    relevance_reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SemanticCandidate:
    block_id: str
    callee: str
    param_index: int
    param_name: str
    expected_entity: str
    actual_entity: str
    argument_expr: str
    confidence: float
    evidence: List[str] = field(default_factory=list)
    sample_callsites: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RuleSelection:
    block_id: str
    file_path: str
    matched_path_rules: List[str] = field(default_factory=list)
    max_rules_per_block: int = 20

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class EvidencePack:
    block_id: str
    core_snippet: str
    scope_snippet: str
    added_only_snippet: str = ""
    related_definitions: List[Dict[str, Any]] = field(default_factory=list)
    ast_summary: Dict[str, Any] = field(default_factory=dict)
    matched_rules: List[MatchedRule] = field(default_factory=list)
    ast_grep_matches: List[Dict[str, Any]] = field(default_factory=list)
    semantic_candidates: List[SemanticCandidate] = field(default_factory=list)
    rule_sources: List[str] = field(default_factory=list)
    context_sources: List[str] = field(default_factory=list)
    usage: str = "starter_only"
    boundary: str = "not_review_boundary"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewRoleTarget:
    role_id: str
    title: str
    objective: str
    risk_focus: List[str] = field(default_factory=list)
    required_probe_questions: List[str] = field(default_factory=list)
    max_suspicions_per_block: int = 3

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReviewRoleTarget":
        return cls(
            role_id=str(data.get("role_id") or data.get("id") or "bug_behavior"),
            title=str(data.get("title") or "Bug / 行为风险审查"),
            objective=str(
                data.get("objective")
                or "发现锚定在新增代码行上的行为变化类 Bug。"
            ),
            risk_focus=[str(item) for item in data.get("risk_focus", [])],
            required_probe_questions=[
                str(item) for item in data.get("required_probe_questions", [])
            ],
            max_suspicions_per_block=int(data.get("max_suspicions_per_block") or 3),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ContextQueryProtocol:
    primary_backend: str = "rg_snapshot_search"
    fallback_backends: List[str] = field(default_factory=lambda: ["tree_sitter"])
    query_budget_per_block: int = 8
    evidence_rounds_per_suspicion: int = 2
    backend_options: Dict[str, Any] = field(default_factory=dict)
    allowed_query_types: List[str] = field(
        default_factory=lambda: [
            "definition",
            "callers",
            "callees",
            "call_chain",
            "references",
            "field_reads",
            "field_writes",
            "lock_effects",
            "config_default",
            "protocol_uses",
            "tests",
        ]
    )
    constraints: List[str] = field(
        default_factory=lambda: [
            "Use rg against the materialized commit snapshot before current working tree files.",
            "Treat review blocks as entry points, not context boundaries.",
            "Use context queries only for a concrete rule judgment or suspicion.",
            "Findings must anchor violation locations on added_lines.",
        ]
    )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewBundle:
    commit: CommitMetadata
    repo_path: str
    snapshot_dir: str
    config_path: str
    files: List[DiffFile]
    review_blocks: List[ReviewBlock]
    ast_contexts: Dict[str, AstFileContext]
    rule_selection: Dict[str, RuleSelection]
    matched_rules: Dict[str, List[MatchedRule]]
    semantic_candidates: List[SemanticCandidate]
    evidence_packs: Dict[str, EvidencePack]
    summary: str
    review_entries: List[ReviewEntry] = field(default_factory=list)
    review_anchors: List[ReviewAnchor] = field(default_factory=list)
    review_contexts: Dict[str, ReviewContext] = field(default_factory=dict)
    review_plan: Dict[str, ReviewPlan] = field(default_factory=dict)
    review_groups: List[ReviewGroup] = field(default_factory=list)
    review_group_coverage: Dict[str, Any] = field(default_factory=dict)
    analysis_context: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    review_mode: str = "dual_track_rg_guided"
    rule_review_targets: Dict[str, List[MatchedRule]] = field(default_factory=dict)
    role_review_targets: List[ReviewRoleTarget] = field(default_factory=list)
    context_query_protocol: ContextQueryProtocol = field(default_factory=ContextQueryProtocol)
    features: InitVar[Optional[Dict[str, Dict[str, Any]]]] = None
    rule_recall_stats: Dict[str, int] = field(default_factory=dict)
    runner_info: Dict[str, Any] = field(default_factory=dict)
    review_source: Dict[str, Any] = field(default_factory=dict)
    timings: Dict[str, Any] = field(default_factory=dict)
    skipped: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def __post_init__(self, features: Optional[Dict[str, Dict[str, Any]]]) -> None:
        from review_groups import build_review_groups, compute_review_group_coverage

        if features is not None and not self.analysis_context:
            self.analysis_context = features
        if not self.review_entries:
            self.review_entries = [ReviewEntry.from_block(block) for block in self.review_blocks]
        if not self.review_anchors:
            self.review_anchors = [ReviewAnchor.from_block(block) for block in self.review_blocks]
        if not self.review_contexts:
            self.review_contexts = {
                block.block_id: ReviewContext.from_block(block)
                for block in self.review_blocks
            }
        if not self.review_plan:
            self.review_plan = {
                block.block_id: ReviewPlan.from_block(block)
                for block in self.review_blocks
            }
        if not self.rule_review_targets:
            self.rule_review_targets = self.matched_rules
        if not self.review_groups:
            self.review_groups = build_review_groups(
                self.review_blocks,
                matched_rules=self.rule_review_targets or self.matched_rules,
                review_plan=self.review_plan,
            )
        if not self.review_group_coverage:
            self.review_group_coverage = compute_review_group_coverage(
                self.review_blocks,
                self.review_groups,
            )
        if not self.role_review_targets:
            self.role_review_targets = [
                ReviewRoleTarget(
                    role_id="bug_behavior",
                    title="Bug / 行为风险审查",
                    objective=(
                        "发现锚定在新增代码行上的行为变化类 Bug。"
                        "不要停留在 starter snippet；当判断依赖调用方、被调方、字段、锁、"
                        "配置、协议或状态上下文时，必须使用 rg 在 commit snapshot 中补充取证。"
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

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        # Compatibility alias for consumers still reading v2's old JSON key.
        data["features"] = data.get("analysis_context", {})
        return data
