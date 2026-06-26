import importlib


OFFICIAL_GRAMMAR_MODULES = {
    "cpp": "tree_sitter_cpp",
    "java": "tree_sitter_java",
    "javascript": "tree_sitter_javascript",
    "python": "tree_sitter_python",
    "typescript": "tree_sitter_typescript",
}

OFFICIAL_GRAMMAR_FUNCTIONS = {
    "typescript": "language_typescript",
}


def _assign_language(parser, language):
    if hasattr(parser, "set_language"):
        parser.set_language(language)
    else:
        parser.language = language
    return parser


def _language_pack_parser(name: str):
    language_pack = importlib.import_module("tree_sitter_language_pack")
    tree_sitter = importlib.import_module("tree_sitter")
    parser = tree_sitter.Parser()
    return _assign_language(parser, language_pack.get_language(name))


def _official_grammar_parser(name: str):
    module_name = OFFICIAL_GRAMMAR_MODULES.get(name)
    if not module_name:
        raise ImportError(f"no official tree-sitter grammar fallback for {name}")
    grammar = importlib.import_module(module_name)
    tree_sitter = importlib.import_module("tree_sitter")
    language_func_name = OFFICIAL_GRAMMAR_FUNCTIONS.get(name, "language")
    language_func = getattr(grammar, language_func_name)
    language = tree_sitter.Language(language_func())
    try:
        return tree_sitter.Parser(language)
    except TypeError:
        parser = tree_sitter.Parser()
        return _assign_language(parser, language)


def _legacy_languages_parser(name: str):
    return importlib.import_module("tree_sitter_languages").get_parser(name)


def get_parser(name: str):
    errors = []
    for parser_factory in (_language_pack_parser, _official_grammar_parser, _legacy_languages_parser):
        try:
            return parser_factory(name)
        except ImportError as exc:
            errors.append(str(exc))
    raise ImportError(
        f"no tree-sitter parser available for {name}; tried tree-sitter-language-pack, "
        f"official grammar package, and tree_sitter_languages: {'; '.join(errors)}"
    )
