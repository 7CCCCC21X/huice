"""1.155.41: the image the bot runs from carries the four files' bytecode.

The image carried none: the Dockerfile's test stage compiled the files (py_compile) and that stage's files stay in it — the image
that runs is the base stage and a marker — and PYTHONDONTWRITEBYTECODE keeps a start from writing any. Every start therefore
compiled 62,000 lines of source before its first line ran: 2 s measured, and 136 MB resident after the imports where 41 MB is with
the bytecode there (the compiler's memory, freed and not handed back to the system).

- The Dockerfile compiles the four files in the base stage, right after copying them, and nowhere after it: the test stage's
  suites and the bot run on that one bytecode.
- Of the kind checked against a file's contents (checked-hash), not its time: used whatever a builder made of the files' times,
  and a file that changed is compiled from its source as before — bytecode of an older source never runs.
- Where the suites run beside such bytecode with no Dockerfile (the image's own layout: its build runs them), each file's is of
  that kind and matches the file.

Run: python tests/test_bytecode.py
"""
import importlib.util
import marshal
import os
import shlex
import subprocess
import sys
import tempfile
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

FILES = "main.py live.py preopen.py rules.py"
STEP = f"RUN python -m compileall -q --invalidation-mode checked-hash {FILES}"
CHECKED = 0b11  # a .pyc's flags (PEP 552): bit 0 — its source's hash, not its time; bit 1 — and the source checked against it


def header(path: Path) -> tuple[bytes, int, bytes]:
    data = path.read_bytes()
    return data[:4], int.from_bytes(data[4:8], "little"), data[8:16]


class BytecodeTests(unittest.TestCase):
    def test_the_dockerfile_compiles_in_the_stage_that_runs(self) -> None:
        docker = ROOT / "Dockerfile"
        if not docker.exists():  # (not in the image: the Dockerfile copies the code and the tests alone, and its build runs this)
            return
        text = docker.read_text(encoding="utf-8")
        base, rest = text[:text.index("FROM base AS test")], text[text.index("FROM base AS test"):]
        self.assertEqual(text.count(STEP), 1, "the one step")
        self.assertGreater(base.index(STEP), base.index(f"COPY {FILES} ./"), "after the files are there")
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", base[:base.index(STEP)])  # (the step writes all the same: the test below)
        for word in ("compileall", "py_compile", f"COPY {FILES}"):  # nothing recompiled or re-copied once it is made
            self.assertNotIn(word, "\n".join(line for line in rest.splitlines() if not line.startswith("#")), word)
        self.assertTrue(text.rstrip().endswith('CMD ["python", "-u", "main.py"]'))  # (run from the source beside it)
        self.assertEqual(text[text.rindex("\nFROM "):].split("\n")[1], "FROM base")

    def test_the_step_itself(self) -> None:
        """The Dockerfile's command on a file here, under the image's setting: bytecode written, of the checked kind; used after
        the file's time changed; and a changed file is compiled from its source."""
        args = shlex.split(STEP.removeprefix("RUN python ").removesuffix(FILES))
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "one.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")

            def value() -> str:
                return subprocess.run([sys.executable, "-c", "import one; print(one.VALUE)"], cwd=tmp, env=env, capture_output=True,
                                      text=True, check=True).stdout.strip()

            self.assertEqual(value(), "1")
            cached = Path(importlib.util.cache_from_source(str(source)))
            self.assertFalse(cached.exists(), "a start writes none (PYTHONDONTWRITEBYTECODE)")
            done = subprocess.run([sys.executable, *args, "one.py"], cwd=tmp, env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(cached.exists(), "the step writes it whatever that setting")
            magic, flags, digest = header(cached)
            self.assertEqual((magic, flags), (importlib.util.MAGIC_NUMBER, CHECKED))
            self.assertEqual(digest, importlib.util.source_hash(source.read_bytes()))
            # what runs is the bytecode: one that says 2 under the source's own hash is what the import gives...
            cached.write_bytes(cached.read_bytes()[:16] + marshal.dumps(compile("VALUE = 2\n", str(source), "exec")))
            self.assertEqual(value(), "2")
            os.utime(source, (1_000_000_000, 1_000_000_000))  # ...and after a builder reset the file's time
            self.assertEqual(value(), "2")
            source.write_text("VALUE = 3\n", encoding="utf-8")  # a changed file: its source, never the old bytecode
            self.assertEqual(value(), "3")
            source.write_text("VALUE = (\n", encoding="utf-8")  # one that does not compile stops the build
            bad = subprocess.run([sys.executable, *args, "one.py"], cwd=tmp, env=env, capture_output=True, text=True)
            self.assertNotEqual(bad.returncode, 0)

    def test_the_bytecode_beside_the_code(self) -> None:
        """In the image's layout the four files' bytecode is the checked kind and matches each file (elsewhere — a checkout, with
        the Dockerfile beside the code — whatever a developer's own runs left is not this suite's to judge)."""
        if (ROOT / "Dockerfile").exists():
            return
        for mod in (m, live, preopen, rules):
            cached = Path(mod.__cached__)
            if not cached.exists():  # (a copy of the files with none made: nothing to check)
                continue
            magic, flags, digest = header(cached)
            other = f"{cached.name}: not the Dockerfile's bytecode (another run's? delete __pycache__ and compile as the Dockerfile does)"
            self.assertEqual((magic, flags), (importlib.util.MAGIC_NUMBER, CHECKED), other)
            self.assertEqual(digest, importlib.util.source_hash(Path(mod.__file__).read_bytes()), other)


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(BytecodeTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("BYTECODE_OK")
