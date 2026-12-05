"""Static safety gate + isolated subprocess runner for generated agent code."""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time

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


class WeakIsolation(RuntimeError):
    """No real isolation backend is available (or an unknown one was forced); refusing to execute generated code."""


_BACKEND: str | None = None
KNOWN = {"docker", "unshare", "sandbox-exec", "weak"}
MAX_OUTPUT = 1_000_000
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _private_dirs() -> list[str]:
    from .. import config

    dirs = ["/home", "/root", "/tmp", "/var", "/mnt", "/srv", "/media", "/run", "/dev/shm", "/opt", _ROOT, str(config.DATA_DIR),
            os.path.expanduser("~")]
    return [d for d in dict.fromkeys(dirs) if d and os.path.isdir(d)]


def _base_python() -> str:
    """The real interpreter behind a venv. Generated code uses only the standard library, so it never needs the venv,
    and the venv usually sits inside the home folder that the sandbox hides."""
    return os.path.realpath(getattr(sys, "_base_executable", "") or sys.executable)


def _mac_profile() -> str:
    from .. import config

    denies = "".join(f'(deny file-read* (subpath "{d}"))' for d in {os.path.expanduser("~"), _ROOT, str(config.DATA_DIR)})
    # SBPL: the last matching rule wins. Re-allow only the Python installation itself (e.g. ~/.pyenv or a framework
    # build), never the home folder, the project or EVORYN's data.
    py = _base_python()
    roots = {os.path.realpath(sys.base_prefix), os.path.dirname(os.path.dirname(py))}
    allows = "".join(f'(allow file-read* (subpath "{r}"))' for r in sorted(roots)
                     if r and r not in ("/", os.path.expanduser("~")) and not _ROOT.startswith(r) and not str(config.DATA_DIR).startswith(r))
    return f'(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (literal "/dev/null")){denies}{allows}'


def _works(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=60, cwd="/").returncode == 0
    except Exception:
        return False


def backend() -> str:
    """Strongest available isolation: docker > unshare (namespaces + private filesystem view) > sandbox-exec > weak."""
    global _BACKEND
    if _BACKEND:
        return _BACKEND
    forced = os.getenv("EVORYN_SANDBOX", "").strip()
    if forced:
        if forced not in KNOWN:
            raise WeakIsolation(f"unknown sandbox backend {forced!r}")
        _BACKEND = forced
        return forced
    if shutil.which("docker") and _works(["docker", "info"]):
        _BACKEND = "docker"
    elif shutil.which("unshare") and _works(_unshare_prefix() + [sys.executable, "-c", "pass"]):
        _BACKEND = "unshare"
    elif shutil.which("sandbox-exec") and _works(["sandbox-exec", "-p", _mac_profile(), _base_python(), "-I", "-S", "-c", "pass"]):
        _BACKEND = "sandbox-exec"
    else:
        _BACKEND = "weak"
    return _BACKEND


def is_strong() -> bool:
    return backend() != "weak"


def _unshare_prefix() -> list[str]:
    # new user, network, pid and MOUNT namespaces; then hide every private directory behind an empty tmpfs
    masks = " ".join(f"mount -t tmpfs -o size=16m tmpfs '{d}' 2>/dev/null;" for d in _private_dirs())
    return ["unshare", "-r", "-n", "-p", "-f", "-m", "--mount-proc", "sh", "-c", f'{masks} cd /; exec "$0" "$@"']


def _command(script_args: list[str]) -> list[str]:
    b = backend()
    if b == "docker":
        image = os.getenv("EVORYN_SANDBOX_IMAGE", "python:3.12-slim")
        return [shutil.which("docker") or "docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--tmpfs", "/tmp:rw,size=64m", "--memory", "256m",
                "--cpus", "1", "--pids-limit", "64", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534",
                image, "python", "-I", "-S", *script_args]
    if b == "unshare":
        return _unshare_prefix() + [sys.executable, "-I", "-S", *script_args]
    if b == "sandbox-exec":
        return ["sandbox-exec", "-p", _mac_profile(), _base_python(), "-I", "-S", *script_args]
    return [sys.executable, "-I", "-S", *script_args]


def _limits():
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024 * 1024, 768 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_FSIZE, (10 * 1024 * 1024, 10 * 1024 * 1024))
    except Exception:
        pass


def _guard_backend():
    if not is_strong() and os.getenv("EVORYN_ALLOW_WEAK_SANDBOX", "").lower() not in {"1", "true", "yes"}:
        raise WeakIsolation("no real isolation backend (docker, unshare or sandbox-exec); set EVORYN_ALLOW_WEAK_SANDBOX=1 "
                            "only for local development")


def _run(args: list[str], stdin: str | None, timeout: int) -> subprocess.CompletedProcess:
    p = subprocess.run(_command(args), input=stdin, capture_output=True, text=True, timeout=timeout,
                       env={"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": "0"}, cwd="/", preexec_fn=_limits)
    p.stdout = (p.stdout or "")[:MAX_OUTPUT]
    p.stderr = (p.stderr or "")[:20_000]
    return p


def run_raw(code: str, timeout: int = 15) -> subprocess.CompletedProcess:
    """Execute arbitrary code under the isolation backend (used by isolation tests; no AST gate)."""
    _guard_backend()
    return _run(["-c", code], None, timeout)


def run_code(code: str, inputs: list[dict], timeout: int = 20) -> list[dict]:
    problems = static_check(code)
    if problems:
        raise UnsafeCode("; ".join(problems))
    _guard_backend()
    t0 = time.time()
    try:
        proc = _run(["-c", HARNESS], json.dumps({"code": code, "inputs": inputs}), timeout)
    except subprocess.TimeoutExpired:
        return [{"ok": False, "error": "timeout"} for _ in inputs]
    elapsed = time.time() - t0
    if proc.returncode != 0:
        return [{"ok": False, "error": (proc.stderr or "crashed")[-400:]} for _ in inputs]
    try:
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        for o in out:
            o["_elapsed"] = elapsed / max(1, len(inputs))
        return out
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
