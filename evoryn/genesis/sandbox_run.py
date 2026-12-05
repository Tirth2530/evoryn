"""Static safety gate + isolated subprocess runner for generated agent code."""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import textwrap

ALLOWED_IMPORTS = {"re", "json", "math", "datetime", "statistics", "itertools", "collections", "string", "decimal",
                   "fractions", "functools", "operator", "unicodedata", "difflib", "typing", "dataclasses"}
BANNED_NAMES = {"eval", "exec", "open", "compile", "__import__", "globals", "locals", "vars", "input", "breakpoint",
                "getattr", "setattr", "delattr", "memoryview", "exit", "quit", "help"}


class UnsafeCode(ValueError):
    pass


def static_check(code: str) -> list[str]:
    problems = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"syntax error: {e}"]
    has_run = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for m in mods:
                if m.split(".")[0] not in ALLOWED_IMPORTS:
                    problems.append(f"import of '{m}' is not allowed")
        elif isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            problems.append(f"use of '{node.id}' is not allowed")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            problems.append(f"dunder attribute '{node.attr}' is not allowed")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            problems.append("global/nonlocal is not allowed")
        elif isinstance(node, ast.FunctionDef) and node.name == "run":
            has_run = True
    if not has_run:
        problems.append("missing `def run(inputs: dict) -> dict`")
    return problems


HARNESS = textwrap.dedent("""
import json, sys
try:
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
except Exception:
    pass
payload = json.loads(sys.stdin.read())
ns = {}
exec(compile(payload["code"], "generated_agent", "exec"), ns)
out = []
for inp in payload["inputs"]:
    try:
        r = ns["run"](inp)
        out.append({"ok": True, "result": r if isinstance(r, dict) else {"result": r}})
    except Exception as e:
        out.append({"ok": False, "error": type(e).__name__ + ": " + str(e)[:300]})
print(json.dumps(out, default=str))
""")


def run_code(code: str, inputs: list[dict], timeout: int = 15) -> list[dict]:
    problems = static_check(code)
    if problems:
        raise UnsafeCode("; ".join(problems))
    env = {"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": "0"}
    proc = subprocess.run([sys.executable, "-I", "-S", "-c", HARNESS], input=json.dumps({"code": code, "inputs": inputs}),
                          capture_output=True, text=True, timeout=timeout, env=env, cwd=os.path.dirname(__file__))
    if proc.returncode != 0:
        return [{"ok": False, "error": (proc.stderr or "crashed")[-400:]} for _ in inputs]
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        return [{"ok": False, "error": "bad output"} for _ in inputs]


def _norm(v) -> str:
    s = str(v).strip().lower()
    s = s.replace("$", "").replace(",", "").replace("usd", "").strip()
    try:
        f = float(s)
        return f"{f:.2f}"
    except ValueError:
        return " ".join(s.split())


def compare(expected: dict, got: dict) -> tuple[bool, list[str]]:
    diffs = []
    for k, ev in expected.items():
        gv = (got or {}).get(k)
        if ev is None:
            if gv not in (None, "", "null"):
                diffs.append(f"{k}: expected null, got {gv!r}")
        elif gv is None or _norm(ev) != _norm(gv):
            diffs.append(f"{k}: expected {ev!r}, got {gv!r}")
    return (not diffs), diffs
