"""Pytest bootstrap: isolate DATA_DIR/DATABASE_URL and strip live LLM keys before app imports."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import tempfile

_PYTEST_TMPDIR = tempfile.mkdtemp(prefix="rolesignal_pytest_")
os.environ["DATA_DIR"] = _PYTEST_TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_PYTEST_TMPDIR) / 'pytest.db').as_posix()}"

# Keep offline/deterministic even when developer backend/.env holds live keys
# (python-dotenv does not overwrite existing env vars, even empty strings).
for _key in ("GEMINI_API_KEY", "LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL"):
    os.environ[_key] = ""

_BACKEND_ROOT = str(Path(__file__).resolve().parents[1])
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ARG001
    db_mod = sys.modules.get("app.database")
    if db_mod is not None:
        eng = getattr(db_mod, "engine", None)
        if eng is not None:
            try:
                eng.dispose()
            except Exception:
                pass
    shutil.rmtree(_PYTEST_TMPDIR, ignore_errors=True)
