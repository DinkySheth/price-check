"""Resolve the contract terms in force on a date by applying amendments clause by clause.

Rules (BUILD_INSTRUCTIONS section 3.3):
- an amendment applies when ``effective <= on_date``; amendments apply in ascending
  effective order, list order breaking ties;
- a change to an existing clause replaces only the listed fields (lists as a whole);
- a change to an unknown clause id creates a new clause;
- ``{"terminated": true}`` removes the clause;
- every merged clause is re-validated; provenance is tracked per field.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import ValidationError

from quote_engine.loader import format_validation_error
from quote_engine.models import CLAUSE_ADAPTER, Contract, ResolutionError


def clause_sort_key(clause_id: str) -> list[tuple[int, int | str]]:
    """Natural sort key for clause ids: '9.1' before '10.2'."""
    return [(0, int(p)) if p.isdigit() else (1, p) for p in clause_id.split(".")]


@dataclass(frozen=True)
class ResolvedClause:
    id: str
    clause: Any  # one of the clause models in quote_engine.models
    provenance: dict[str, str]  # field name -> document id
    document_order: tuple[str, ...] = field(repr=False, default=())

    @property
    def source(self) -> str:
        """Short source string, e.g. 'MSA + Amendment 2'."""
        return source_string(self.provenance, self.document_order)

    def applies(self, item: str) -> bool:
        return getattr(self.clause, "applies", lambda _i: False)(item)


def source_string(provenance: dict[str, str], document_order: tuple[str, ...] = ()) -> str:
    """Unique contributing document ids, in document order (first appearance otherwise)."""
    seen: list[str] = []
    for doc in provenance.values():
        if doc not in seen:
            seen.append(doc)
    if document_order:
        rank = {d: i for i, d in enumerate(document_order)}
        seen.sort(key=lambda d: rank.get(d, len(rank)))
    return " + ".join(seen)


@dataclass(frozen=True)
class ResolvedTerms:
    on_date: date
    contract: Contract
    clauses: dict[str, ResolvedClause]
    documents_in_force: list[str]

    def of_type(self, *types: type) -> list[ResolvedClause]:
        """Clauses whose model is one of ``types``, in natural clause-id order."""
        found = [rc for rc in self.clauses.values() if isinstance(rc.clause, types)]
        return sorted(found, key=lambda rc: clause_sort_key(rc.id))

    def for_item(self, item: str, *types: type) -> list[ResolvedClause]:
        """Clauses of ``types`` that apply to ``item``."""
        return [rc for rc in self.of_type(*types) if rc.applies(item)]


def resolve(contract: Contract, on_date: date) -> ResolvedTerms:
    """Return the validated terms in force on ``on_date`` with per-field provenance."""
    base = contract.base
    if on_date < base.effective:
        raise ResolutionError(
            f"{on_date} is before the base agreement {base.id} became effective "
            f"({base.effective}); no terms are in force"
        )

    raw: dict[str, dict[str, Any]] = {}
    models: dict[str, Any] = {}
    provenance: dict[str, dict[str, str]] = {}
    for clause_id, clause in base.clauses.items():
        raw[clause_id] = clause.model_dump(exclude_unset=True)
        models[clause_id] = clause
        provenance[clause_id] = {name: base.id for name in raw[clause_id]}

    documents = [base.id]
    for amendment in sorted(contract.amendments, key=lambda a: a.effective):
        if amendment.effective > on_date:
            break
        documents.append(amendment.id)
        for clause_id, change in amendment.changes.items():
            where = f"{amendment.id} (effective {amendment.effective}), clause {clause_id}"
            if change.get("terminated") is True:
                if clause_id not in raw:
                    raise ResolutionError(f"{where}: terminates a clause that is not in force")
                del raw[clause_id], models[clause_id], provenance[clause_id]
                continue
            if clause_id in raw:
                merged = {**raw[clause_id], **change}
                prov = {**provenance[clause_id], **{name: amendment.id for name in change}}
            else:
                if "type" not in change:
                    raise ResolutionError(f"{where}: creates a new clause but has no 'type' field")
                merged = dict(change)
                prov = {name: amendment.id for name in change}
            try:
                model = CLAUSE_ADAPTER.validate_python(merged)
            except ValidationError as err:
                detail = format_validation_error(f"clause {clause_id} after merging", err)
                raise ResolutionError(
                    f"{where}: the amended clause is invalid.\n{detail}"
                ) from None
            raw[clause_id], models[clause_id], provenance[clause_id] = merged, model, prov

    order = tuple(documents)
    clauses = {
        cid: ResolvedClause(cid, models[cid], provenance[cid], order)
        for cid in sorted(models, key=clause_sort_key)
    }
    return ResolvedTerms(on_date, contract, clauses, documents)


def resolution_dates(contract: Contract) -> list[date]:
    """Every date on which the terms change (base and each amendment effective date)."""
    dates = {contract.base.effective} | {a.effective for a in contract.amendments}
    return sorted(dates)
