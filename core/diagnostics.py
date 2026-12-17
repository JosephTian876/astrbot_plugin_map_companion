"""Package-local diagnostic sink. Resolve methods at the call site for host attribution."""

from __future__ import annotations

import sys
from typing import Any, Protocol


class DiagnosticSink(Protocol):
    def debug(self, message: str, *args: object, **kwargs: Any) -> None: ...
    def info(self, message: str, *args: object, **kwargs: Any) -> None: ...
    def warning(self, message: str, *args: object, **kwargs: Any) -> None: ...


class PreviewSink:
    """Keep standalone diagnostics local without configuring the embedding process."""

    def debug(self, message: str, *args: object, **kwargs: Any) -> None:
        pass

    def info(self, message: str, *args: object, **kwargs: Any) -> None:
        print("[MapCompanion]", message % args if args else message, file=sys.stderr)

    warning = info


logger: DiagnosticSink = PreviewSink()
