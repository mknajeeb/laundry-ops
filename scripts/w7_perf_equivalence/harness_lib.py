"""Shared pieces for the Supervisor production-versus-optimized equivalence harness.

Read-only. Nothing here writes to any database.

The reference is the deployed production code at ``PRODUCTION_COMMIT`` taken straight
from git. Its top-level package is renamed ``backend`` -> ``prod_backend`` so both
code bases import in one process and read through one cursor, inside one
consistent-snapshot transaction. The rename is mechanical, and ``build_reference``
proves it by reversing the rename and comparing every file with the git blob.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

PRODUCTION_COMMIT = "48d236b37bbed36222adc9108979584590b0f6a9"
REFERENCE_PACKAGE = "prod_backend"
DEFAULT_REFERENCE_ROOT = Path(os.environ.get("W7_REFERENCE_ROOT", "/tmp/w7-prodref"))

_IMPORT_RE = re.compile(r"(?<![\w.])backend(?=[.\s])")
_REVERSE_RE = re.compile(r"(?<![\w.])" + REFERENCE_PACKAGE + r"(?=[.\s])")


def _git(repo: Path, *args: str) -> bytes:
    env = dict(os.environ)
    env.setdefault("DEVELOPER_DIR", "/Library/Developer/CommandLineTools")
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env).stdout


def rename_source(text: str) -> str:
    """Rename the package in import statements and dotted module strings."""
    return _IMPORT_RE.sub(REFERENCE_PACKAGE, text)


def unrename_source(text: str) -> str:
    return _REVERSE_RE.sub("backend", text)


def build_reference(repo: Path, dest: Path = DEFAULT_REFERENCE_ROOT, commit: str = PRODUCTION_COMMIT) -> dict[str, Any]:
    """Extract ``backend/`` at ``commit`` as ``prod_backend/`` and prove it is pristine."""
    resolved = _git(repo, "rev-parse", f"{commit}^{{commit}}").decode().strip()
    archive = _git(repo, "archive", "--format=tar", resolved, "backend")
    pkg = dest / REFERENCE_PACKAGE
    if pkg.exists():
        import shutil

        shutil.rmtree(pkg)
    pkg.mkdir(parents=True)
    files = 0
    mismatched: list[str] = []
    renamed_files = 0
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            if not member.isfile() or not member.name.startswith("backend/"):
                continue
            raw = tar.extractfile(member).read()
            rel = member.name[len("backend/") :]
            out = pkg / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            if rel.endswith(".py"):
                text = raw.decode("utf-8")
                new = rename_source(text)
                if new != text:
                    renamed_files += 1
                if unrename_source(new) != text:
                    mismatched.append(rel)
                out.write_text(new, encoding="utf-8")
            else:
                out.write_bytes(raw)
            files += 1
    if mismatched:
        raise RuntimeError(f"rename is not reversible for: {mismatched[:5]}")
    return {
        "commit": resolved,
        "files": files,
        "python_files_renamed": renamed_files,
        "reversible": True,
        "root": str(dest),
    }


def add_paths(optimized_root: Path, reference_root: Path = DEFAULT_REFERENCE_ROOT) -> None:
    for entry in (str(reference_root), str(optimized_root)):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"


# ---------------------------------------------------------------------------
# Read-only access
# ---------------------------------------------------------------------------

READ_PREFIXES = ("SELECT", "SHOW", "WITH", "EXPLAIN", "(")

# Every harness connection is bounded: no statement may run longer than this, and the
# value cannot be raised above the hard cap by an environment variable.
DEFAULT_MAX_STATEMENT_MS = 30_000
HARD_CAP_STATEMENT_MS = 60_000


class ReadOnlyViolation(RuntimeError):
    pass


def max_statement_ms() -> int:
    try:
        requested = int(os.environ.get("W7_MAX_STATEMENT_MS", DEFAULT_MAX_STATEMENT_MS))
    except ValueError:
        requested = DEFAULT_MAX_STATEMENT_MS
    return max(1_000, min(requested, HARD_CAP_STATEMENT_MS))


def _first_two(row) -> tuple[int, int]:
    if isinstance(row, dict):
        values = list(row.values())
    else:
        values = list(row)
    return int(values[0]), int(values[1])


def apply_session_safeguards(raw_cursor, statement_ms: int | None = None) -> dict[str, int]:
    """Make the SERVER refuse writes on this connection and bound every statement.

    The client-side ``Tracer`` guard is a second line. This is the first: a session in
    ``TRANSACTION READ ONLY`` mode cannot change data even if a bug bypassed the client
    guard. The settings are read back from the server and the harness aborts if either
    is not in force.
    """
    limit = int(statement_ms) if statement_ms is not None else max_statement_ms()
    limit = max(1_000, min(limit, HARD_CAP_STATEMENT_MS))
    raw_cursor.execute("SET SESSION TRANSACTION READ ONLY")
    raw_cursor.execute(f"SET SESSION MAX_EXECUTION_TIME={limit}")
    raw_cursor.execute("SELECT @@session.transaction_read_only AS ro, @@session.max_execution_time AS met")
    read_only, bound = _first_two(raw_cursor.fetchone())
    if read_only != 1 or bound != limit:
        raise ReadOnlyViolation(
            f"server did not apply the session safeguards (read_only={read_only}, max_execution_time={bound})"
        )
    return {"transaction_read_only": read_only, "max_execution_time_ms": bound}


class Tracer:
    """Counts statements, rows and time. Blocks anything that is not a read."""

    def __init__(self, cursor):
        self._c = cursor
        self.statements: list[dict[str, Any]] = []
        self._last: dict[str, Any] | None = None
        self._cpu_marks: list[float] = []

    # statement API used by the application ---------------------------------
    def execute(self, sql, params=None, *args, **kwargs):
        text = " ".join(str(sql).split())
        if not text.upper().startswith(READ_PREFIXES):
            raise ReadOnlyViolation("non-read statement blocked: " + text[:80])
        started = time.perf_counter()
        try:
            if params is not None:
                return self._c.execute(sql, params, *args, **kwargs)
            return self._c.execute(sql, *args, **kwargs)
        finally:
            entry = {
                "sql": text,
                "ms": (time.perf_counter() - started) * 1000.0,
                "rows": None,
                "params": repr(params) if params is not None else "",
            }
            self.statements.append(entry)
            self._last = entry

    def fetchall(self):
        rows = self._c.fetchall()
        if self._last is not None and self._last["rows"] is None:
            self._last["rows"] = len(rows)
        return rows

    def fetchone(self):
        row = self._c.fetchone()
        if self._last is not None and self._last["rows"] is None:
            self._last["rows"] = 1 if row else 0
        return row

    def fetchmany(self, *a, **k):
        rows = self._c.fetchmany(*a, **k)
        if self._last is not None:
            self._last["rows"] = (self._last["rows"] or 0) + len(rows)
        return rows

    def __getattr__(self, name):
        return getattr(self._c, name)

    def __iter__(self):
        return iter(self._c)

    # reporting -------------------------------------------------------------
    def reset(self):
        self.statements.clear()
        self._last = None

    def summary(self, top: int = 5) -> dict[str, Any]:
        total_ms = sum(s["ms"] for s in self.statements)
        rows = sum(int(s["rows"] or 0) for s in self.statements)
        slowest = sorted(self.statements, key=lambda s: -s["ms"])[:top]
        return {
            "statements": len(self.statements),
            "sql_ms": round(total_ms, 1),
            "rows": rows,
            "slowest": [
                {"ms": round(s["ms"], 1), "rows": s["rows"], "sql": s["sql"][:140]} for s in slowest
            ],
        }


class SharedSnapshot:
    """One connection, one consistent read-only snapshot, handed out as many cursors."""

    def __init__(self, conn):
        self.conn = conn
        self.raw = conn.cursor(dictionary=True, buffered=True)
        self.safeguards = apply_session_safeguards(self.raw)
        self.tracer = Tracer(self.raw)
        self.begin()

    def begin(self):
        self.raw.execute("ROLLBACK")
        self.raw.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")

    def end(self):
        self.raw.execute("ROLLBACK")

    # get_db()-compatible facade -------------------------------------------
    def connection(self):
        snap = self

        class _Conn:
            def cursor(self, *a, **k):
                return snap.tracer

            def close(self):
                return None

            def commit(self):
                raise ReadOnlyViolation("commit attempted on read-only harness")

            def rollback(self):
                return None

        return _Conn()


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------


def jsonable(value: Any) -> Any:
    if isinstance(value, (datetime,)):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def _plain_keys(value: Any) -> Any:
    """JSON cannot key a dict by a tuple (order-instance keys). Use repr, which keeps types."""
    if isinstance(value, dict):
        return {
            (k if isinstance(k, (str, int, float, bool)) or k is None else repr(k)): _plain_keys(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_plain_keys(v) for v in value]
    return value


def canonical(payload: Any) -> str:
    return json.dumps(_plain_keys(payload), sort_keys=True, default=jsonable, separators=(",", ":"))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


_PII_PATH = re.compile(r"(employee|name|scanner|user|customer|phone|email)", re.I)


def diff_paths(a: Any, b: Any, path: str = "$", out: list[str] | None = None, limit: int = 25) -> list[str]:
    """First differing JSON paths between two values (for failure reports)."""
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if type(a) is not type(b):
        out.append(f"{path}: type {type(a).__name__} != {type(b).__name__}")
    elif isinstance(a, dict):
        for key in sorted(set(a) | set(b), key=str):
            if key not in a:
                out.append(f"{path}.{key}: missing in reference")
            elif key not in b:
                out.append(f"{path}.{key}: missing in optimized")
            else:
                diff_paths(a[key], b[key], f"{path}.{key}", out, limit)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} != {len(b)}")
        for index, (x, y) in enumerate(zip(a, b)):
            diff_paths(x, y, f"{path}[{index}]", out, limit)
    elif a != b:
        if isinstance(a, str) and _PII_PATH.search(path):
            out.append(f"{path}: <redacted text> != <redacted text>")  # no staff or customer names in reports
        else:
            out.append(f"{path}: {a!r} != {b!r}")
    return out[:limit]
