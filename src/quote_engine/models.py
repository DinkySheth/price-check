"""Pydantic models, enums and error types for contracts, orders, history and index data.

Models validate shape and simple rules only. They contain no contract values.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    TypeAdapter,
    field_validator,
    model_validator,
)

# --------------------------------------------------------------------------- errors


class QuoteEngineError(Exception):
    """Base class for all errors the engine reports to the user."""


class DataError(QuoteEngineError):
    """A data file is missing, malformed or inconsistent."""


class ResolutionError(QuoteEngineError):
    """Contract terms could not be resolved for a date."""


class PricingError(QuoteEngineError):
    """A price could not be calculated (no clause, missing index value...)."""


# --------------------------------------------------------------------------- number types


def _reject_non_decimal(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("expected a number, got a boolean")
    if isinstance(value, float):
        raise ValueError(
            "binary floating-point values are not allowed; numbers must be loaded as Decimal"
        )
    return value


Dec = Annotated[Decimal, BeforeValidator(_reject_non_decimal), Field(allow_inf_nan=False)]
NonNegDec = Annotated[Dec, Field(ge=0)]
PosDec = Annotated[Dec, Field(gt=0)]
Percent = Annotated[Dec, Field(ge=0, le=100)]
MonthKey = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
NonEmptyStr = Annotated[str, Field(min_length=1)]


def _unique_months(months: list[int]) -> list[int]:
    if len(set(months)) != len(months):
        raise ValueError("adjust_months contains duplicates")
    return months


AdjustMonths = Annotated[
    list[Annotated[int, Field(ge=1, le=12)]],
    Field(min_length=1),
    AfterValidator(_unique_months),
]


class Period(StrEnum):
    CALENDAR_MONTH = "calendar_month"
    CALENDAR_QUARTER = "calendar_quarter"
    CALENDAR_YEAR = "calendar_year"


class ClauseType(StrEnum):
    FORMULA_PRICE = "formula_price"
    FX_FORMULA_PRICE = "fx_formula_price"
    VOLUME_DISCOUNT = "volume_discount"
    TIME_LIMITED_DISCOUNT = "time_limited_discount"
    PAYMENT_DISCOUNT = "payment_discount"
    AGGREGATE_REBATE = "aggregate_rebate"
    RENEWAL = "renewal"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- clauses


class _ItemClause(_Model):
    title: NonEmptyStr
    applies_to: Literal["all"] | Annotated[list[NonEmptyStr], Field(min_length=1)]

    def applies(self, item: str) -> bool:
        return self.applies_to == "all" or item in self.applies_to


class FormulaPrice(_ItemClause):
    type: Literal["formula_price"]
    base_price: PosDec
    base_index: PosDec
    index_series: NonEmptyStr
    adjust_months: AdjustMonths
    lag_months: int = Field(ge=0)
    collar_pct: Percent | None = None


class FxFormulaPrice(_ItemClause):
    type: Literal["fx_formula_price"]
    commodity_series: NonEmptyStr
    fx_series: NonEmptyStr
    divisor: PosDec
    premium_per_unit: Dec
    adjust_months: AdjustMonths
    lag_months: int = Field(ge=0)


class Tier(_Model):
    min_qty: NonNegDec
    discount_pct: Percent


class VolumeDiscount(_ItemClause):
    type: Literal["volume_discount"]
    period: Period
    tiers: Annotated[list[Tier], Field(min_length=1)]
    stack_group: NonEmptyStr | None = None

    @field_validator("tiers")
    @classmethod
    def _ascending(cls, tiers: list[Tier]) -> list[Tier]:
        for lower, upper in zip(tiers, tiers[1:], strict=False):
            if upper.min_qty <= lower.min_qty:
                raise ValueError("tiers must be listed in strictly ascending min_qty order")
        return tiers


class TimeLimitedDiscount(_ItemClause):
    type: Literal["time_limited_discount"]
    discount_pct: Percent
    valid_from: date
    valid_to: date
    min_order_qty: NonNegDec = Decimal(0)
    stack_group: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _dates_in_order(self) -> TimeLimitedDiscount:
        if self.valid_to < self.valid_from:
            raise ValueError(f"valid_to {self.valid_to} is before valid_from {self.valid_from}")
        return self


class PaymentDiscount(_ItemClause):
    type: Literal["payment_discount"]
    discount_pct: Percent
    pay_within_days: int = Field(ge=0)


class AggregateRebate(_ItemClause):
    type: Literal["aggregate_rebate"]
    period: Period
    threshold_value: NonNegDec
    rebate_pct: Percent
    retroactive: StrictBool
    conditions: str | None = None


class Renewal(_Model):
    type: Literal["renewal"]
    title: NonEmptyStr
    term_end: date
    notice_days: int = Field(ge=0)
    renew_months: int = Field(gt=0)


PriceClause = FormulaPrice | FxFormulaPrice

Clause = Annotated[
    FormulaPrice
    | FxFormulaPrice
    | VolumeDiscount
    | TimeLimitedDiscount
    | PaymentDiscount
    | AggregateRebate
    | Renewal,
    Field(discriminator="type"),
]

CLAUSE_ADAPTER: TypeAdapter[Any] = TypeAdapter(Clause)


# --------------------------------------------------------------------------- contract


class Item(_Model):
    name: NonEmptyStr
    unit: NonEmptyStr


class BaseDocument(_Model):
    id: NonEmptyStr
    effective: date
    clauses: dict[NonEmptyStr, Clause]


class Amendment(_Model):
    id: NonEmptyStr
    effective: date
    changes: dict[NonEmptyStr, dict[str, Any]] = Field(min_length=1)

    @field_validator("changes")
    @classmethod
    def _check_changes(cls, changes: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        for clause_id, change in changes.items():
            if not change:
                raise ValueError(f"clause {clause_id}: change entry is empty")
            if "terminated" in change:
                if change != {"terminated": True}:
                    raise ValueError(
                        f'clause {clause_id}: a termination must be exactly {{"terminated": true}}'
                    )
        return changes


class Contract(_Model):
    id: NonEmptyStr
    buyer: NonEmptyStr
    supplier: NonEmptyStr
    currency: NonEmptyStr
    items: dict[NonEmptyStr, Item] = Field(min_length=1)
    base: BaseDocument
    amendments: list[Amendment] = []

    @model_validator(mode="after")
    def _cross_checks(self) -> Contract:
        problems: list[str] = []
        doc_ids = [self.base.id] + [a.id for a in self.amendments]
        dupes = sorted({d for d in doc_ids if doc_ids.count(d) > 1})
        if dupes:
            problems.append(f"document ids must be unique; duplicated: {', '.join(dupes)}")

        def check_items(where: str, applies_to: Any) -> None:
            if isinstance(applies_to, list):
                for item in applies_to:
                    if item not in self.items:
                        problems.append(
                            f"{where}: applies_to item '{item}' is not in contract items"
                        )

        for clause_id, clause in self.base.clauses.items():
            check_items(f"{self.base.id} clause {clause_id}", getattr(clause, "applies_to", None))
        for amendment in self.amendments:
            if amendment.effective < self.base.effective:
                problems.append(
                    f"{amendment.id}: effective date {amendment.effective} is before the base "
                    f"agreement {self.base.id} effective date {self.base.effective}"
                )
            for clause_id, change in amendment.changes.items():
                check_items(f"{amendment.id} clause {clause_id}", change.get("applies_to"))
        if problems:
            raise ValueError("; ".join(problems))
        return self


# --------------------------------------------------------------------------- orders, history


class OrderLine(_Model):
    item: NonEmptyStr
    qty: PosDec


class Order(_Model):
    date: date
    lines: list[OrderLine] = Field(min_length=1)


class HistoryEntry(_Model):
    order_id: NonEmptyStr
    date: date
    item: NonEmptyStr
    qty: PosDec
    net_value: NonNegDec


HISTORY_ADAPTER: TypeAdapter[list[HistoryEntry]] = TypeAdapter(list[HistoryEntry])

IndexData = dict[str, dict[str, Decimal]]
INDEX_ADAPTER: TypeAdapter[dict[str, dict[MonthKey, Dec]]] = TypeAdapter(
    dict[NonEmptyStr, dict[MonthKey, Dec]]
)
