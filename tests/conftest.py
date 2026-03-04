from __future__ import annotations

import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT_STR = str(PROJECT_ROOT)

if PROJECT_ROOT_STR not in sys.path:
    sys.path.insert(0, PROJECT_ROOT_STR)


def _purge_foreign_app_modules() -> None:
    loaded_app = sys.modules.get("app")
    loaded_path = Path(getattr(loaded_app, "__file__", "")).resolve() if loaded_app else None

    if loaded_path is None or loaded_path.is_relative_to(PROJECT_ROOT):
        return

    to_drop = [name for name in list(sys.modules) if name == "app" or name.startswith("app.")]
    for name in to_drop:
        sys.modules.pop(name, None)


_purge_foreign_app_modules()

