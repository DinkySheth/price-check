# extraction (interface only)

This package defines **only** the interface for a future component that turns contract
documents (PDF, Word) into the structured `contract.json` the quote engine reads.
Nothing here is implemented: no document parsing, no OCR, no model calls.

## Interface

```python
from pathlib import Path
from quote_engine.extraction import ContractExtractor


class MyExtractor:  # satisfies ContractExtractor structurally
    def extract(self, documents: list[Path]) -> dict: ...
```

`extract` receives the main agreement and its amendments and returns a `dict` shaped
exactly like `contract.json` (see the project README, "File formats").

## Rules for any future extractor

1. **Its output must pass validation.** Save the result as JSON and run
   `python -m quote_engine validate --contract <file> --index <index file>`.
   Anything that fails is rejected; the engine never guesses missing values.
2. **A person must review the output before use.** Extraction can misread numbers,
   dates, tiers or which amendment changed which field. Compare every clause with the
   signed documents (`python -m quote_engine terms --date ...` shows each field and the
   document it came from) before using it for a quote.
3. **Extraction never takes part in calculations.** The engine's maths stays
   deterministic `Decimal` arithmetic over validated JSON.
