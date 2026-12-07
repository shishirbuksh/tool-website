#!/usr/bin/env python
"""Minimal test runner for deployments without pytest.

Usage (on the VPS, from the project root):

    ./venv/bin/python scripts/run_seo_tests.py \
        tests/test_adsense_readiness.py tests/test_seo_regressions.py

It runs plain ``test_*`` functions plus ``test_*`` methods on ``Test*``
classes. Tests that need pytest fixtures (parameters other than ``self``) are
reported as skipped instead of failing. No third-party test dependency is used.
"""

from __future__ import annotations

import importlib.util
import inspect
import os
import sys
import traceback
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")

try:
    import pytest  # noqa: F401
except ModuleNotFoundError:
    _stub = types.ModuleType("pytest")
    _stub.fixture = lambda *a, **kw: (a[0] if (a and callable(a[0]) and not kw) else (lambda fn: fn))
    _stub.mark = type("Mark", (), {"__getattr__": lambda self, name: (lambda *a, **kw: (lambda fn: fn))})()
    sys.modules["pytest"] = _stub

import django  # noqa: E402

django.setup()

try:
    from django.test.utils import setup_test_environment

    setup_test_environment()
except Exception:  # pragma: no cover - best effort for a bare deploy venv
    pass


def _load_module(path: Path):
    name = f"_deploy_test_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        msg = f"cannot load {path}"
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _callable_needs_fixtures(fn) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return any(p.default is inspect.Parameter.empty for p in params.values())


def _run_one(label: str, fn) -> tuple[bool, str]:
    try:
        fn()
        return True, ""
    except Exception:
        return False, traceback.format_exc()


def main(argv: list[str]) -> int:
    targets = [Path(a) for a in argv[1:]] or [
        ROOT / "tests" / "test_adsense_readiness.py",
        ROOT / "tests" / "test_seo_regressions.py",
    ]

    passed = 0
    failed: list[tuple[str, str]] = []
    skipped: list[str] = []

    for target in targets:
        module = _load_module(target)
        for name, obj in sorted(vars(module).items()):
            if name.startswith("test_") and inspect.isfunction(obj):
                label = f"{target.name}::{name}"
                if _callable_needs_fixtures(obj):
                    skipped.append(label)
                    continue
                ok, err = _run_one(label, obj)
                if ok:
                    passed += 1
                else:
                    failed.append((label, err))
            elif name.startswith("Test") and inspect.isclass(obj):
                instance = obj()
                for meth_name, meth in sorted(vars(obj).items()):
                    if not meth_name.startswith("test_") or not callable(meth):
                        continue
                    label = f"{target.name}::{name}::{meth_name}"
                    bound = getattr(instance, meth_name)
                    if _callable_needs_fixtures(bound):
                        skipped.append(label)
                        continue
                    ok, err = _run_one(label, bound)
                    if ok:
                        passed += 1
                    else:
                        failed.append((label, err))

    print(f"\n{passed} passed, {len(failed)} failed, {len(skipped)} skipped")
    for label in skipped:
        print(f"SKIP {label} (requires pytest fixture)")
    for label, err in failed:
        print(f"\nFAIL {label}\n{err}")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
