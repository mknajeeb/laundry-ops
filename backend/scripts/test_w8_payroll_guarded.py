"""Run W8 tests with the approved W1 guard without importing W1 application code.

Run from the W8 worktree root. Set W1_DB_GUARD_ROOT to the worktree containing
0192af8f and supply the six TEST_MYSQL_* settings documented by that worktree.
"""

import importlib.util
import os
from pathlib import Path
import sys

import pytest


def main():
    root = os.environ.get("W1_DB_GUARD_ROOT")
    if not root:
        raise SystemExit("Set W1_DB_GUARD_ROOT to W1's attested database safeguard worktree.")
    tests = Path(root).resolve() / "backend" / "tests"
    sys.path.insert(0, str(Path.cwd()))

    def load(name, filename):
        spec = importlib.util.spec_from_file_location(name, tests / filename)
        if spec is None or spec.loader is None:
            raise SystemExit(f"Cannot load the W1 safeguard file {filename}.")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    load("backend.tests.db_safety", "db_safety.py")
    hooks = load("w1_attested_pytest_plugin", "conftest.py")

    class Guard:
        pytest_addoption = staticmethod(hooks.pytest_addoption)
        pytest_configure = staticmethod(hooks.pytest_configure)
        pytest_collection_modifyitems = staticmethod(hooks.pytest_collection_modifyitems)

    class Markers:
        @staticmethod
        def pytest_configure(config):
            config.addinivalue_line("markers", "isolated_db: uses a disposable, attested MySQL schema")

    return pytest.main(sys.argv[1:], plugins=[Guard(), Markers()])


if __name__ == "__main__":
    raise SystemExit(main())
