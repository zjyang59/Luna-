import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))


class TreeSitterCompatTest(unittest.TestCase):
    def setUp(self):
        sys.modules.pop("tree_sitter_compat", None)

    def tearDown(self):
        sys.modules.pop("tree_sitter_compat", None)

    def test_prefers_language_pack_for_modern_python_bindings(self):
        calls = []

        class FakeParser:
            def __init__(self):
                self.language = None

        fake_tree_sitter = types.SimpleNamespace(Parser=FakeParser)
        fake_language_pack = types.SimpleNamespace(
            get_language=lambda name: "language:" + name,
        )
        modules = {
            "tree_sitter": fake_tree_sitter,
            "tree_sitter_language_pack": fake_language_pack,
        }

        real_import = importlib.import_module

        def fake_import(name, package=None):
            calls.append(name)
            return modules.get(name) or real_import(name, package)

        with patch("importlib.import_module", side_effect=fake_import):
            compat = importlib.import_module("tree_sitter_compat")
            parser = compat.get_parser("python")

        self.assertEqual(parser.language, "language:python")
        self.assertIn("tree_sitter_language_pack", calls)

    def test_falls_back_to_tree_sitter_languages_when_language_pack_is_missing(self):
        fallback_parser = object()
        fake_languages = types.SimpleNamespace(get_parser=lambda name: fallback_parser)

        real_import = importlib.import_module

        def fake_import(name, package=None):
            if name == "tree_sitter_language_pack":
                raise ImportError("missing new language pack")
            if name in ("tree_sitter", "tree_sitter_python"):
                raise ImportError("missing official parser package")
            if name == "tree_sitter_languages":
                return fake_languages
            return real_import(name, package)

        with patch("importlib.import_module", side_effect=fake_import):
            compat = importlib.import_module("tree_sitter_compat")
            parser = compat.get_parser("python")

        self.assertIs(parser, fallback_parser)

    def test_falls_back_to_official_python_grammar_when_language_pack_is_missing(self):
        class FakeLanguage:
            def __init__(self, capsule):
                self.capsule = capsule

        class FakeParser:
            def __init__(self, language=None):
                self.language = language

        fake_tree_sitter = types.SimpleNamespace(Language=FakeLanguage, Parser=FakeParser)
        fake_python_grammar = types.SimpleNamespace(language=lambda: "python-capsule")

        real_import = importlib.import_module

        def fake_import(name, package=None):
            if name == "tree_sitter_language_pack":
                raise ImportError("missing new language pack")
            if name == "tree_sitter":
                return fake_tree_sitter
            if name == "tree_sitter_python":
                return fake_python_grammar
            return real_import(name, package)

        with patch("importlib.import_module", side_effect=fake_import):
            compat = importlib.import_module("tree_sitter_compat")
            parser = compat.get_parser("python")

        self.assertEqual(parser.language.capsule, "python-capsule")

    def test_falls_back_to_official_grammar_packages_for_core_languages(self):
        class FakeLanguage:
            def __init__(self, capsule):
                self.capsule = capsule

        class FakeParser:
            def __init__(self, language=None):
                self.language = language

        fake_tree_sitter = types.SimpleNamespace(Language=FakeLanguage, Parser=FakeParser)
        grammar_modules = {
            "tree_sitter_cpp": types.SimpleNamespace(language=lambda: "cpp-capsule"),
            "tree_sitter_java": types.SimpleNamespace(language=lambda: "java-capsule"),
            "tree_sitter_javascript": types.SimpleNamespace(language=lambda: "javascript-capsule"),
            "tree_sitter_typescript": types.SimpleNamespace(
                language_typescript=lambda: "typescript-capsule",
                language_tsx=lambda: "tsx-capsule",
            ),
        }

        real_import = importlib.import_module

        def fake_import(name, package=None):
            if name == "tree_sitter_language_pack":
                raise ImportError("missing new language pack")
            if name == "tree_sitter":
                return fake_tree_sitter
            if name in grammar_modules:
                return grammar_modules[name]
            return real_import(name, package)

        with patch("importlib.import_module", side_effect=fake_import):
            compat = importlib.import_module("tree_sitter_compat")
            parsers = {
                name: compat.get_parser(name)
                for name in ("cpp", "java", "javascript", "typescript")
            }

        self.assertEqual(parsers["cpp"].language.capsule, "cpp-capsule")
        self.assertEqual(parsers["java"].language.capsule, "java-capsule")
        self.assertEqual(parsers["javascript"].language.capsule, "javascript-capsule")
        self.assertEqual(parsers["typescript"].language.capsule, "typescript-capsule")


if __name__ == "__main__":
    unittest.main()
