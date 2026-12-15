"""Every lint or type suppression must name its rule and say why.

Scans backend/**/*.py and frontend/src/**/*.{js,jsx,ts,tsx}. A suppression
passes only when it names a specific code or rule (where the tool has one)
and gives a reason of at least three words: after " -- " on the same line,
or in a plain comment on the line directly above.

    cd backend && pytest tests/test_no_unjustified_suppressions.py -v

Directive words are built from pieces below so this file holds none itself.
"""
import os
import re
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SKIP_DIRS = {"node_modules", "__pycache__", ".pytest_cache", "site-packages"}
JS_EXTS = {".js", ".jsx", ".ts", ".tsx"}
MIN_REASON_WORDS = 3

NO_QA = "no" + "qa"
TYPE_IGNORE = "type: " + "ignore"
ESLINT_DISABLE = "eslint-" + "disable"
TS_IGNORE = "@ts-" + "ignore"

# (name, directive regex, regex that proves a specific code/rule, or None)
PY_DIRECTIVES = [
    ("no" "qa", r"no" r"qa\b", r"no" r"qa\s*:\s*[A-Z]+[0-9]+(\s*,\s*[A-Z]+[0-9]+)*"),
    ("type-ignore", r"type\s*:\s*ig" r"nore\b", r"ig" r"nore\[[\w\-, ]+\]"),
    ("pylint", r"pylint\s*:\s*dis" r"able\b", r"dis" r"able\s*=\s*[\w\-]+"),
    ("bandit", r"no" r"sec\b", r"no" r"sec\s+B[0-9]+"),
    ("pragma", r"pragma\s*:\s*no\s+co" r"ver\b", None),
    ("fmt", r"fmt\s*:\s*(?:of" r"f|sk" r"ip)\b", None),
]
JS_DIRECTIVES = [
    ("eslint", r"eslint-dis" r"able(?:-next-line|-line)?\b",
     r"eslint-dis" r"able(?:-next-line|-line)?\s+(?!--)[@\w][\w\-/@]*"),
    ("ts", r"@ts-(?:ig" r"nore|expect-error|no" r"check)\b", None),
    ("istanbul", r"istanbul\s+ig" r"nore\b", None),
]
PY_RE = [(n, re.compile(r"#\s*" + d), c and re.compile(c)) for n, d, c in PY_DIRECTIVES]
JS_RE = [(n, re.compile(r"(?://|/\*)\s*" + d), c and re.compile(c)) for n, d, c in JS_DIRECTIVES]
TS_ANY = re.compile(r"(?::\s*any\b|\bas\s+any\b|<any>)")
REASON = re.compile(r"\s--\s+(.*)$")
COMMENT_PREFIXES = ("#", "//", "/*", "*")


def _skip_dir(name):
    return name in SKIP_DIRS or name.startswith(("venv", ".venv"))


def _walk(top, exts):
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames[:] = sorted(d for d in dirnames if not _skip_dir(d))
        for name in sorted(filenames):
            if os.path.splitext(name)[1] in exts:
                yield Path(dirpath, name)


def _words(text):
    return len(text.replace("*/", " ").replace("}", " ").split())


def _is_directive(line, python):
    return any(rx.search(line) for _, rx, _ in (PY_RE if python else JS_RE))


def _justified(lines, i, tail, python):
    same_line = REASON.search(tail)
    if same_line and _words(same_line.group(1)) >= MIN_REASON_WORDS:
        return True
    if i == 0:
        return False
    above = lines[i - 1].strip()
    if not above.startswith(COMMENT_PREFIXES) or _is_directive(above, python):
        return False
    return _words(above.lstrip("#/* ")) >= MIN_REASON_WORDS


def _check_file(path, root, python):
    offenders = []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    rel = path.relative_to(root).as_posix()
    for i, line in enumerate(lines):
        hits = []
        for _, rx, code_rx in (PY_RE if python else JS_RE):
            m = rx.search(line)
            if m:
                tail = line[m.start():]
                hits.append((tail, code_rx is None or bool(code_rx.search(tail))))
        if path.suffix in (".ts", ".tsx"):
            m = TS_ANY.search(line)
            if m:
                hits.append((line[m.start():], True))
        for tail, has_code in hits:
            if not (has_code and _justified(lines, i, tail, python)):
                offenders.append(f"{rel}:{i + 1}: {line.strip()}")
                break
    return offenders


def scan(root, seen=None):
    """Return "path:line: text" for every unjustified suppression under root."""
    root = Path(root)
    seen = Counter() if seen is None else seen
    offenders = []
    for path in _walk(root / "backend", {".py"}):
        seen["py"] += 1
        offenders += _check_file(path, root, python=True)
    for path in _walk(root / "frontend" / "src", JS_EXTS):
        seen["js"] += 1
        offenders += _check_file(path, root, python=False)
    return offenders


def test_repo_has_no_unjustified_suppressions():
    offenders = scan(REPO)
    assert offenders == [], "Add a rule and a reason (\" -- why\"):\n" + "\n".join(offenders)


def test_scan_reads_real_python_and_js_files():
    seen = Counter()
    scan(REPO, seen)
    assert seen["py"] > 0 and seen["js"] > 0, seen


def _plant(tmp_path, rel, text):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return scan(tmp_path)


BAD = [
    ("backend/a.py", "import os  # " + NO_QA + ": E402\n"),
    ("backend/a.py", "import os  # " + NO_QA + "\n"),
    ("backend/a.py", "import os  # " + NO_QA + " -- bare code is never enough\n"),
    ("backend/a.py", "import os  # " + NO_QA + ": E402 -- too short\n"),
    ("backend/a.py", "# ok\nimport os  # " + NO_QA + ": E402\n"),
    ("backend/a.py", "x = f()  # " + TYPE_IGNORE + " -- the stub is wrong\n"),
    ("frontend/src/a.js", "// " + ESLINT_DISABLE + "-next-line\nrun();\n"),
    ("frontend/src/a.js", "/* " + ESLINT_DISABLE + " */\nrun();\n"),
    ("frontend/src/a.jsx", "// " + ESLINT_DISABLE + "-next-line react-hooks/exhaustive-deps\n"),
    ("frontend/src/a.ts", "// " + TS_IGNORE + "\nconst x = 1;\n"),
    ("frontend/src/a.ts", "const x: any = load();\n"),
]


@pytest.mark.parametrize("rel,text", BAD)
def test_unjustified_suppression_is_reported(tmp_path, rel, text):
    offenders = _plant(tmp_path, rel, text)
    assert len(offenders) == 1 and offenders[0].startswith(rel + ":"), offenders


GOOD = [
    ("backend/a.py", "import os  # " + NO_QA + ": E402 -- env must be set first\n"),
    ("backend/a.py", "# server reads env at import\nimport os  # " + NO_QA + ": E402\n"),
    ("backend/a.py", "x = f()  # " + TYPE_IGNORE + "[assignment] -- the stub is wrong\n"),
    ("backend/a.py", "x = f()  # pylint: dis" "able=no-member -- generated at runtime\n"),
    ("frontend/src/a.js",
     "// " + ESLINT_DISABLE + "-next-line react-hooks/exhaustive-deps -- caller owns the deps\n"),
    ("frontend/src/a.js",
     "// The caller passes the deps.\n// " + ESLINT_DISABLE + "-next-line react-hooks/exhaustive-deps\n"),
    ("frontend/src/a.ts", "// " + TS_IGNORE + " -- upstream types are wrong\nconst x = 1;\n"),
    ("frontend/src/a.js", "const o = { k: any };\n"),
    ("frontend/src/node_modules/a.js", "// " + ESLINT_DISABLE + "\n"),
    ("backend/venv/a.py", "import os  # " + NO_QA + "\n"),
    ("backend/__pycache__/a.py", "import os  # " + NO_QA + "\n"),
]


@pytest.mark.parametrize("rel,text", GOOD)
def test_justified_or_skipped_suppression_passes(tmp_path, rel, text):
    assert _plant(tmp_path, rel, text) == []
