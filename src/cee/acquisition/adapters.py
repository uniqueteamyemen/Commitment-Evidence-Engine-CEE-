"""Dependency-light source adapter registration and extension loading."""
from __future__ import annotations

import importlib
from typing import Any, Callable


SourceAdapter = Callable[[Any, Any, dict[str, Any]], str]


class SourceAdapterRegistry:
    """Runtime registry; source types are identifiers, not a closed enum."""

    def __init__(self) -> None:
        self._adapters: dict[str, SourceAdapter] = {}
        self._uri_normalizers: dict[str, Callable[[str], str]] = {}

    def register(
        self,
        source_type: str,
        adapter: SourceAdapter,
        *,
        source_uri_normalizer: Callable[[str], str] | None = None,
        replace: bool = False,
    ) -> None:
        key = source_type.strip().lower() if isinstance(source_type, str) else ""
        if not key or len(key) > 64:
            raise ValueError("source_type must contain 1-64 characters")
        if not callable(adapter):
            raise TypeError("source adapter must be callable")
        if source_uri_normalizer is not None and not callable(source_uri_normalizer):
            raise TypeError("source_uri_normalizer must be callable")
        if key in self._adapters and not replace:
            raise ValueError(f"source adapter {key!r} is already registered")
        self._adapters[key] = adapter
        if source_uri_normalizer is None:
            self._uri_normalizers.pop(key, None)
        else:
            self._uri_normalizers[key] = source_uri_normalizer

    def get(self, source_type: str) -> SourceAdapter | None:
        return self._adapters.get(source_type.strip().lower())

    def get_uri_normalizer(
        self, source_type: str
    ) -> Callable[[str], str] | None:
        return self._uri_normalizers.get(source_type.strip().lower())

    def types(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

    def __len__(self) -> int:
        return len(self._adapters)


def register_adapter_modules(
    service: Any, module_names: tuple[str, ...] | list[str]
) -> None:
    """Load extension modules exposing register_adapters(registry, service)."""
    for module_name in module_names:
        name = module_name.strip()
        if not name:
            continue
        module = importlib.import_module(name)
        hook = getattr(module, "register_adapters", None)
        if not callable(hook):
            raise RuntimeError(
                f"source adapter module {name!r} must expose register_adapters(registry, service)"
            )
        hook(service.adapters, service)
