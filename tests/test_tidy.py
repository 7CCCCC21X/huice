"""1.155.41: two things a review of the four files turned up that nothing checked.

- preopen.Controller defined ``sprinting`` twice. The later definition is the one a class keeps, so the earlier never ran — and it
  was written in terms of poll_wait, which asks sprinting: had the later one ever been renamed or moved out, the first call would
  not have returned. No name is defined twice in one place now (a property's getter and setter are one name's two halves).
- main.py annotated three functions with ``Callable`` and never imported it (annotations are not evaluated as the module loads, so
  nothing failed; anything that reads them — typing.get_type_hints — did). Every annotation in the four files names something
  that is there.

Run: python tests/test_tidy.py
"""
import ast
import inspect
import sys
import typing
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live
import preopen
import rules

MODULES = (m, live, preopen, rules)
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def halves(node: ast.AST) -> bool:
    """A definition that is another half of a name already there: a property's setter or deleter, a typing.overload."""
    for d in getattr(node, "decorator_list", ()):
        if isinstance(d, ast.Attribute) and d.attr in ("setter", "deleter", "getter"):
            return True
        if (isinstance(d, ast.Name) and d.id == "overload") or (isinstance(d, ast.Attribute) and d.attr == "overload"):
            return True
    return False


def twice(tree: ast.AST) -> list[str]:
    """Each name a module, a class or a function body defines more than once (def / async def / class), with its lines."""
    found = []
    for scope in ast.walk(tree):
        if not isinstance(scope, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        seen: dict[str, int] = {}
        for node in scope.body:  # (the scope's own statements: a def under an if / try is a choice between two, not a repeat)
            if isinstance(node, DEFS) and not halves(node):
                if node.name in seen:
                    found.append(f"{getattr(scope, 'name', 'module')}.{node.name}: lines {seen[node.name]} and {node.lineno}")
                seen[node.name] = node.lineno
    return found


class TidyTests(unittest.TestCase):
    def test_no_name_defined_twice(self) -> None:
        for mod in MODULES:
            self.assertEqual(twice(ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))), [], mod.__name__)
        # the check itself: a repeat is found in a class, a module and a function; a property's two halves are not one
        sample = ("class A:\n    def f(self): return 1\n    @property\n    def p(self): return 1\n    @p.setter\n    def p(self, v): pass\n"
                  "    def f(self): return 2\n\ndef g(): pass\n\nasync def g(): pass\n\ndef h():\n    def k(): pass\n    def k(): pass\n")
        self.assertEqual(twice(ast.parse(sample)), ["module.g: lines 9 and 11", "A.f: lines 2 and 7", "h.k: lines 14 and 15"])
        # the one that was: what the mode asks is the listings' clock, not the poll's own answer turned round
        source = inspect.getsource(preopen.Controller.sprinting)
        self.assertIn("self.listed_at.items()", source)
        self.assertNotIn("self.poll_wait()", source)
        self.assertIn("if self.sprinting():", inspect.getsource(preopen.Controller.poll_wait))

    def test_every_annotation_names_something(self) -> None:
        checked, missing = 0, []

        def check(fn, mod, owner) -> None:
            nonlocal checked
            checked += 1
            try:
                typing.get_type_hints(fn, globalns=vars(mod), localns=dict(vars(owner)) if inspect.isclass(owner) else None)
            except Exception as error:  # (a NameError for a name that is not there; anything else is as much a broken annotation)
                missing.append(f"{mod.__name__}.{fn.__qualname__}: {type(error).__name__}: {error}")

        def walk(owner, mod, seen: set, depth: int = 0) -> None:
            for obj in list(vars(owner).values()):
                fn = obj.__func__ if isinstance(obj, (staticmethod, classmethod)) else obj
                if isinstance(fn, property):
                    for half in (fn.fget, fn.fset):
                        if half is not None:
                            check(half, mod, owner)
                elif inspect.isfunction(fn) and fn.__module__ == mod.__name__:
                    check(fn, mod, owner)
                elif inspect.isclass(fn) and fn.__module__ == mod.__name__ and fn not in seen and depth < 3:
                    seen.add(fn)
                    walk(fn, mod, seen, depth + 1)

        for mod in MODULES:
            walk(mod, mod, set())
        self.assertEqual(missing, [])
        self.assertGreater(checked, 3000, "the four files' functions and methods were all looked at")
        self.assertIs(typing.get_type_hints(m.preopen_own_values)["plain"].__origin__, __import__("collections.abc").abc.Callable)


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(TidyTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("TIDY_OK")
