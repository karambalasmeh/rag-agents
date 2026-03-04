from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.infrastructure.bootstrap import ServiceContainer


def __getattr__(name: str) -> Any:
    if name == "ServiceContainer":
        from app.infrastructure.bootstrap import ServiceContainer

        return ServiceContainer
    if name == "build_container":
        from app.infrastructure.bootstrap import build_container

        return build_container
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["ServiceContainer", "build_container"]
