import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

from models import AstFileContext, CallSite, ScopeRange
from tree_sitter_compat import get_parser


@dataclass(frozen=True)
class LanguageDefinition:
    language_id: str
    extensions: Set[str] = field(default_factory=set)
    filenames: Set[str] = field(default_factory=set)
    tree_sitter_language: str = ""
    ast_grep_language: str = ""


LANGUAGE_DEFINITIONS: Dict[str, LanguageDefinition] = {
    "c": LanguageDefinition("c", extensions={".c"}, tree_sitter_language="c", ast_grep_language="C"),
    "cpp": LanguageDefinition(
        "cpp",
        extensions={".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp"},
        tree_sitter_language="cpp",
        ast_grep_language="Cpp",
    ),
    "go": LanguageDefinition("go", extensions={".go"}, tree_sitter_language="go", ast_grep_language="Go"),
    "java": LanguageDefinition(
        "java",
        extensions={".java"},
        tree_sitter_language="java",
        ast_grep_language="Java",
    ),
    "javascript": LanguageDefinition(
        "javascript",
        extensions={".js", ".mjs", ".jsx"},
        tree_sitter_language="javascript",
        ast_grep_language="JavaScript",
    ),
    "typescript": LanguageDefinition(
        "typescript",
        extensions={".ts", ".tsx"},
        tree_sitter_language="typescript",
        ast_grep_language="TypeScript",
    ),
    "php": LanguageDefinition("php", extensions={".php"}, tree_sitter_language="php", ast_grep_language="Php"),
    "python": LanguageDefinition(
        "python",
        extensions={".py"},
        tree_sitter_language="python",
        ast_grep_language="Python",
    ),
    "swift": LanguageDefinition(
        "swift",
        extensions={".swift"},
        tree_sitter_language="swift",
        ast_grep_language="Swift",
    ),
    "cmake": LanguageDefinition("cmake", filenames={"CMakeLists.txt"}),
}

LANGUAGE_ALIASES = {
    "c++": "cpp",
    "cplusplus": "cpp",
    "cc": "cpp",
    "cpp": "cpp",
    "js": "javascript",
    "javascript": "javascript",
    "node": "node",
    "nodejs": "node",
    "node_js": "node",
    "ts": "typescript",
    "tsx": "typescript",
    "typescript": "typescript",
    **{language_id: language_id for language_id in LANGUAGE_DEFINITIONS},
}

EXTENSION_TO_LANGUAGE = {
    extension: definition.language_id
    for definition in LANGUAGE_DEFINITIONS.values()
    for extension in definition.extensions
}
FILENAME_TO_LANGUAGE = {
    filename: definition.language_id
    for definition in LANGUAGE_DEFINITIONS.values()
    for filename in definition.filenames
}


def normalize_language(value: str) -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        return ""
    raw = raw.replace("-", "_").replace(" ", "_")
    return LANGUAGE_ALIASES.get(raw, raw)


def known_path_language_names() -> Set[str]:
    return set(LANGUAGE_DEFINITIONS) | {"node"}


def is_code_file(file_path: str) -> bool:
    path = Path(file_path)
    return path.name in FILENAME_TO_LANGUAGE or path.suffix in EXTENSION_TO_LANGUAGE


def detect_language(file_path: str) -> str:
    path = Path(file_path)
    if path.name in FILENAME_TO_LANGUAGE:
        return FILENAME_TO_LANGUAGE[path.name]
    return EXTENSION_TO_LANGUAGE.get(path.suffix, "unknown")


def _node_text(node, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="ignore")


def _first_line_text(node, source_bytes: bytes) -> str:
    return _node_text(node, source_bytes).strip().splitlines()[0][:240]


class LanguageAdapter:
    language_id = "generic"
    function_node_types: Set[str] = {
        "function_definition",
        "function_declaration",
        "method_declaration",
        "function_item",
        "function",
        "method",
        "constructor_declaration",
        "constructor_or_destructor_definition",
    }
    class_node_types: Set[str] = {
        "class_specifier",
        "class_definition",
        "class_declaration",
        "struct_specifier",
        "interface_declaration",
        "interface_definition",
        "enum_specifier",
    }
    top_level_node_types: Set[str] = {
        "declaration",
        "field_declaration",
        "var_declaration",
        "const_declaration",
        "variable_declaration",
        "lexical_declaration",
        "assignment",
    }
    root_node_types: Set[str] = {"translation_unit", "module", "program", "source_file"}
    identifier_node_types: Set[str] = {
        "identifier",
        "field_identifier",
        "type_identifier",
        "qualified_identifier",
        "qualified_name",
        "namespace_identifier",
        "property_identifier",
        "destructor_name",
    }
    param_list_node_types: Set[str] = {"parameter_list", "formal_parameters", "parameters"}
    param_declaration_node_types: Set[str] = {
        "parameter_declaration",
        "formal_parameter",
        "required_formal_parameter",
        "optional_parameter",
    }
    call_node_types: Set[str] = {"call_expression"}

    def parser_name(self) -> str:
        definition = LANGUAGE_DEFINITIONS.get(self.language_id)
        return definition.tree_sitter_language if definition else ""

    def parse_context(self, file_path: str, content: str) -> Optional[AstFileContext]:
        parser_name = self.parser_name()
        if not parser_name:
            return None
        parser = get_parser(parser_name)
        source_bytes = content.encode("utf-8", errors="ignore")
        tree = parser.parse(source_bytes)
        return self.extract_context(tree.root_node, source_bytes, parser_name)

    def extract_context(self, root, source_bytes: bytes, parser_name: str) -> AstFileContext:
        functions: List[ScopeRange] = []
        classes: List[ScopeRange] = []
        top_levels: List[ScopeRange] = []
        callsites: List[CallSite] = []
        seen_scopes = set()
        seen_calls = set()

        def visit(node) -> None:
            if node.type in self.function_node_types:
                key = ("function", node.start_point[0], node.end_point[0])
                if key not in seen_scopes:
                    seen_scopes.add(key)
                    functions.append(self.scope_from_node(node, source_bytes, kind="function"))
            elif node.type in self.class_node_types:
                key = ("class", node.start_point[0], node.end_point[0])
                if key not in seen_scopes:
                    seen_scopes.add(key)
                    classes.append(self.scope_from_node(node, source_bytes, kind="class"))
            elif node.type in self.top_level_node_types and node.parent is not None:
                if node.parent.type in self.root_node_types:
                    key = ("top_level", node.start_point[0], node.end_point[0])
                    if key not in seen_scopes:
                        seen_scopes.add(key)
                        top_levels.append(
                            self.scope_from_node(node, source_bytes, kind="top_level", default_name="<declaration>")
                        )
            if node.type in self.call_node_types:
                symbol = self.extract_call_symbol(node, source_bytes)
                if symbol:
                    key = (symbol, node.start_point[0])
                    if key not in seen_calls:
                        seen_calls.add(key)
                        callsites.append(
                            CallSite(
                                symbol=symbol,
                                line=int(node.start_point[0] + 1),
                                expression=_first_line_text(node, source_bytes),
                            )
                        )
            for child in node.children:
                visit(child)

        visit(root)
        return AstFileContext(
            parser_backend=f"tree-sitter:{parser_name}",
            functions=functions,
            classes=classes,
            top_level_ranges=top_levels,
            callsites=callsites,
        )

    def scope_from_node(
        self,
        node,
        source_bytes: bytes,
        kind: str,
        default_name: str = "<anonymous>",
    ) -> ScopeRange:
        return ScopeRange(
            kind=kind,
            name=self.extract_name(node, source_bytes) or default_name,
            start_line=int(node.start_point[0] + 1),
            end_line=int(node.end_point[0] + 1),
            signature=_first_line_text(node, source_bytes),
            params=self.extract_params(node, source_bytes) if kind in ("function", "method") else [],
        )

    def extract_name(self, node, source_bytes: bytes) -> str:
        if node.type in self.identifier_node_types:
            return _node_text(node, source_bytes).strip()
        for field_name in ("name", "declarator", "function", "left", "property"):
            child = node.child_by_field_name(field_name)
            if child is not None:
                name = self.extract_name(child, source_bytes)
                if name:
                    return name
        for child in node.children:
            if child.type in self.identifier_node_types:
                return _node_text(child, source_bytes).strip()
        for child in node.children:
            name = self.extract_name(child, source_bytes)
            if name:
                return name
        return ""

    def find_param_list(self, node):
        for child in node.children:
            if child.type in self.param_list_node_types:
                return child
        declarator = node.child_by_field_name("declarator")
        if declarator is not None:
            for child in declarator.children:
                if child.type in self.param_list_node_types:
                    return child
        return None

    def extract_params(self, node, source_bytes: bytes) -> List[str]:
        param_list = self.find_param_list(node)
        if param_list is None:
            return []
        params: List[str] = []
        for child in param_list.children:
            if child.type not in self.param_declaration_node_types:
                continue
            name = self.extract_name(child, source_bytes)
            if name and name not in ("void",):
                params.append(name)
        return params

    def extract_call_symbol(self, node, source_bytes: bytes) -> str:
        function_node = node.child_by_field_name("function")
        if function_node is None and node.children:
            function_node = node.children[0]
        if function_node is None:
            return ""
        return _node_text(function_node, source_bytes).strip()

    def build_block_ast_summary(
        self,
        ast_context: AstFileContext,
        scope: Optional[ScopeRange],
        enclosing_class: Optional[ScopeRange],
        start_line: int,
        end_line: int,
        added_lines: List[int],
        content: str = "",
    ) -> Dict[str, object]:
        call_names = [
            item.symbol
            for item in ast_context.callsites
            if start_line <= item.line <= end_line
        ]
        added_line_set = set(added_lines)
        added_call_names = [
            item.symbol
            for item in ast_context.callsites
            if item.line in added_line_set
        ]
        qualified_scope_name = self.qualified_scope_name(scope, enclosing_class)
        return {
            "adapter": self.language_id,
            "parser_backend": ast_context.parser_backend,
            "scope_start": scope.start_line if scope else start_line,
            "scope_end": scope.end_line if scope else end_line,
            "enclosing_class": enclosing_class.name if enclosing_class else "",
            "qualified_scope_name": qualified_scope_name,
            "calls": call_names[:12],
            "added_calls": added_call_names[:12],
            "semantic_markers": [],
            "rg_queries": self.build_rg_queries(scope, enclosing_class, added_call_names),
            "callee_queries": added_call_names[:12],
            "config_queries": [],
            "test_queries": self.build_test_queries(scope, enclosing_class),
            "confidence": "high" if ast_context.parser_backend.startswith("tree-sitter:") else "low",
        }

    def qualified_scope_name(
        self,
        scope: Optional[ScopeRange],
        enclosing_class: Optional[ScopeRange],
    ) -> str:
        if scope is None:
            return ""
        if enclosing_class and enclosing_class.name:
            return f"{enclosing_class.name}.{scope.name}"
        return scope.name

    def build_rg_queries(
        self,
        scope: Optional[ScopeRange],
        enclosing_class: Optional[ScopeRange],
        added_calls: List[str],
    ) -> List[str]:
        queries: List[str] = []
        if enclosing_class and enclosing_class.name:
            queries.append(f"class {re.escape(enclosing_class.name)}")
        if scope and scope.name and scope.name not in ("<anonymous>", "<top-level>"):
            queries.append(f"{re.escape(scope.name)}\\(")
        queries.extend(added_calls[:8])
        return _dedupe(queries)

    def build_test_queries(
        self,
        scope: Optional[ScopeRange],
        enclosing_class: Optional[ScopeRange],
    ) -> List[str]:
        queries: List[str] = []
        if enclosing_class and enclosing_class.name:
            queries.append(f"{enclosing_class.name}Test")
        if scope and scope.name and scope.name not in ("<anonymous>", "<top-level>"):
            queries.append(scope.name)
        return _dedupe(queries)


def _dedupe(items: List[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for item in items:
        if not item or item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return ordered


class CppAdapter(LanguageAdapter):
    language_id = "cpp"

    def qualified_scope_name(
        self,
        scope: Optional[ScopeRange],
        enclosing_class: Optional[ScopeRange],
    ) -> str:
        if scope is None:
            return ""
        if "::" in scope.name:
            return scope.name
        if enclosing_class and enclosing_class.name:
            return f"{enclosing_class.name}::{scope.name}"
        return scope.name

    def build_rg_queries(
        self,
        scope: Optional[ScopeRange],
        enclosing_class: Optional[ScopeRange],
        added_calls: List[str],
    ) -> List[str]:
        queries = super().build_rg_queries(scope, enclosing_class, added_calls)
        qualified = self.qualified_scope_name(scope, enclosing_class)
        if qualified:
            queries.insert(0, re.escape(qualified))
        return _dedupe(queries)


class CAdapter(CppAdapter):
    language_id = "c"


class JavaAdapter(LanguageAdapter):
    language_id = "java"
    function_node_types = {"method_declaration", "constructor_declaration"}
    class_node_types = {"class_declaration", "interface_declaration", "enum_declaration"}
    call_node_types = {"method_invocation", "object_creation_expression"}

    def scope_from_node(
        self,
        node,
        source_bytes: bytes,
        kind: str,
        default_name: str = "<anonymous>",
    ) -> ScopeRange:
        java_kind = "method" if node.type == "method_declaration" else kind
        if node.type == "constructor_declaration":
            java_kind = "constructor"
        return ScopeRange(
            kind=java_kind,
            name=self.extract_name(node, source_bytes) or default_name,
            start_line=int(node.start_point[0] + 1),
            end_line=int(node.end_point[0] + 1),
            signature=_first_line_text(node, source_bytes),
            params=self.extract_params(node, source_bytes) if java_kind in ("method", "constructor") else [],
        )

    def extract_call_symbol(self, node, source_bytes: bytes) -> str:
        if node.type == "method_invocation":
            name = node.child_by_field_name("name")
            obj = node.child_by_field_name("object")
            name_text = _node_text(name, source_bytes).strip() if name is not None else ""
            obj_text = _node_text(obj, source_bytes).strip() if obj is not None else ""
            if obj_text and name_text:
                return f"{obj_text}.{name_text}"
            return name_text
        raw = super().extract_call_symbol(node, source_bytes)
        return raw

    def extract_annotations_for_scope(self, scope: Optional[ScopeRange], source_bytes: bytes) -> List[str]:
        if scope is None:
            return []
        lines = source_bytes.decode("utf-8", errors="ignore").splitlines()
        annotations: List[str] = []
        index = max(0, scope.start_line - 1)
        while index < min(len(lines), scope.end_line):
            raw = lines[index].strip()
            if not raw:
                index += 1
                continue
            if raw.startswith("@"):
                annotations.append(raw)
                index += 1
                continue
            break
        return annotations

    def build_block_ast_summary(
        self,
        ast_context: AstFileContext,
        scope: Optional[ScopeRange],
        enclosing_class: Optional[ScopeRange],
        start_line: int,
        end_line: int,
        added_lines: List[int],
        content: str = "",
    ) -> Dict[str, object]:
        summary = super().build_block_ast_summary(
            ast_context,
            scope,
            enclosing_class,
            start_line,
            end_line,
            added_lines,
            content=content,
        )
        source_bytes = content.encode("utf-8", errors="ignore")
        if not source_bytes:
            return summary
        annotations = self.extract_annotations_for_scope(scope, source_bytes)
        markers: List[str] = []
        config_queries: List[str] = []
        for annotation in annotations:
            if annotation.startswith("@Async"):
                markers.append("async_entry")
                match = re.search(r'"([^"]+)"', annotation)
                if match:
                    config_queries.append(match.group(1))
            if annotation.startswith("@Transactional"):
                markers.append("transaction_boundary")
        summary["annotations"] = annotations
        summary["semantic_markers"] = _dedupe(list(summary.get("semantic_markers", [])) + markers)
        summary["config_queries"] = _dedupe(list(summary.get("config_queries", [])) + config_queries)
        rg_queries = list(summary.get("rg_queries", []))
        rg_queries.extend(re.escape(annotation) for annotation in annotations)
        rg_queries.extend(config_queries)
        summary["rg_queries"] = _dedupe(rg_queries)
        return summary

    def build_rg_queries(
        self,
        scope: Optional[ScopeRange],
        enclosing_class: Optional[ScopeRange],
        added_calls: List[str],
    ) -> List[str]:
        queries: List[str] = []
        if enclosing_class and enclosing_class.name:
            queries.append(f"class {re.escape(enclosing_class.name)}")
        if scope and scope.name and scope.name not in ("<anonymous>", "<top-level>"):
            queries.append(f"{re.escape(scope.name)}\\(")
        queries.extend(added_calls[:8])
        return _dedupe(queries)


class JavaScriptAdapter(LanguageAdapter):
    language_id = "javascript"
    function_node_types = {
        "function_declaration",
        "method_definition",
        "arrow_function",
        "function",
        "generator_function_declaration",
    }
    class_node_types = {"class_declaration"}


class TypeScriptAdapter(JavaScriptAdapter):
    language_id = "typescript"


ADAPTERS: Dict[str, LanguageAdapter] = {
    "c": CAdapter(),
    "cpp": CppAdapter(),
    "go": LanguageAdapter(),
    "java": JavaAdapter(),
    "javascript": JavaScriptAdapter(),
    "php": LanguageAdapter(),
    "python": LanguageAdapter(),
    "swift": LanguageAdapter(),
    "typescript": TypeScriptAdapter(),
}
for language_id, adapter in list(ADAPTERS.items()):
    if adapter.language_id == "generic":
        adapter.language_id = language_id


def get_adapter(language: str) -> Optional[LanguageAdapter]:
    normalized = normalize_language(language)
    if normalized == "node":
        normalized = "javascript"
    return ADAPTERS.get(normalized)
