"""Interface for a future contract extractor (PDF/Word -> contract JSON).

Interface only: nothing here reads documents or calls any model. See README.md.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ContractExtractor(Protocol):
    """Turns signed contract documents into contract-JSON-shaped data.

    The returned dict must have the shape of ``contract.json`` (see the project README) and
    must pass ``python -m quote_engine validate``. A person must review the output against
    the signed documents before it is used for any quote.
    """

    def extract(self, documents: list[Path]) -> dict[str, Any]:
        """Return contract data extracted from ``documents`` (main agreement first)."""
        ...


__all__ = ["ContractExtractor"]
