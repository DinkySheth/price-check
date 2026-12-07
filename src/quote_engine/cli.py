"""Command-line interface: ``python -m quote_engine {quote,terms,validate}``.

Exit codes: 0 success, 1 validation or data error (message on stderr), 2 usage error.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from quote_engine.loader import (
    cross_check,
    load_contract,
    load_history,
    load_index,
    load_order,
)
from quote_engine.models import (
    FormulaPrice,
    FxFormulaPrice,
    QuoteEngineError,
)
from quote_engine.quote import DEFAULT_EXPIRY_WARNING_DAYS, build_quote, what_if
from quote_engine.report import (
    render_json,
    render_terms_text,
    render_text,
    render_what_if_text,
)
from quote_engine.resolver import resolution_dates, resolve

DATA = Path("data")
DEFAULTS = {
    "order": DATA / "order.json",
    "contract": DATA / "contract.json",
    "index": DATA / "index_series.json",
    "history": DATA / "order_history.json",
}


# --------------------------------------------------------------------------- arg types


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid date '{text}' (expected YYYY-MM-DD)") from None


def _what_if_spec(text: str) -> tuple[str, list[Decimal]]:
    item, sep, qty_text = text.rpartition(":")
    if not sep or not item or not qty_text:
        raise argparse.ArgumentTypeError(f"invalid --what-if '{text}' (expected ITEM:q1,q2,...)")
    quantities = []
    for part in qty_text.split(","):
        try:
            qty = Decimal(part.strip())
        except InvalidOperation:
            raise argparse.ArgumentTypeError(f"invalid quantity '{part}' in --what-if") from None
        if not qty.is_finite() or qty <= 0:
            raise argparse.ArgumentTypeError(f"quantity '{part}' in --what-if must be > 0")
        quantities.append(qty)
    return item, quantities


def _non_negative_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number of days '{text}'") from None
    if value < 0:
        raise argparse.ArgumentTypeError("--expiry-warning-days must be >= 0")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quote_engine", description="Contract-aware order quote engine."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    q = sub.add_parser("quote", help="price an order against the contract terms")
    q.add_argument("--order", type=Path, default=DEFAULTS["order"])
    q.add_argument("--contract", type=Path, default=DEFAULTS["contract"])
    q.add_argument("--index", type=Path, default=DEFAULTS["index"])
    q.add_argument("--history", type=Path, default=DEFAULTS["history"])
    q.add_argument("--date", type=_iso_date, help="price as of this date instead of the order date")
    q.add_argument("--json", action="store_true", help="output JSON instead of text")
    q.add_argument(
        "--what-if",
        type=_what_if_spec,
        metavar="ITEM:q1,q2,...",
        help="compare one line of ITEM at several quantities (no rebate)",
    )
    q.add_argument(
        "--expiry-warning-days",
        type=_non_negative_int,
        default=DEFAULT_EXPIRY_WARNING_DAYS,
        help=f"flag promotions ending within N days (default {DEFAULT_EXPIRY_WARNING_DAYS})",
    )

    t = sub.add_parser("terms", help="show the clauses in force on a date, with provenance")
    t.add_argument("--contract", type=Path, default=DEFAULTS["contract"])
    t.add_argument("--date", type=_iso_date, required=True)

    v = sub.add_parser("validate", help="validate data files")
    v.add_argument("--contract", type=Path, default=DEFAULTS["contract"])
    v.add_argument("--index", type=Path)
    v.add_argument("--history", type=Path)
    v.add_argument("--order", type=Path)
    return parser


# --------------------------------------------------------------------------- commands


def cmd_quote(args: argparse.Namespace) -> str:
    contract = load_contract(args.contract)
    index = load_index(args.index)
    history = load_history(args.history)
    if args.what_if:
        item, quantities = args.what_if
        on = args.date or load_order(args.order).date
        result = what_if(contract, index, history, item, quantities, on, args.expiry_warning_days)
        return render_json(result) if args.json else render_what_if_text(result)
    order = load_order(args.order)
    result = build_quote(contract, index, history, order, args.date, args.expiry_warning_days)
    return render_json(result) if args.json else render_text(result)


def cmd_terms(args: argparse.Namespace) -> str:
    return render_terms_text(resolve(load_contract(args.contract), args.date))


def validate_files(
    contract_path: Path,
    index_path: Path | None = None,
    history_path: Path | None = None,
    order_path: Path | None = None,
) -> list[str]:
    """Return a list of problems (empty when everything is valid)."""
    problems: list[str] = []

    def attempt(loader, path):
        if path is None:
            return None
        try:
            return loader(path)
        except QuoteEngineError as exc:
            problems.append(str(exc))
            return None

    contract = attempt(load_contract, contract_path)
    index = attempt(load_index, index_path)
    history = attempt(load_history, history_path)
    order = attempt(load_order, order_path)
    if contract is None:
        return problems

    # Resolve on every date the terms change, so every amendment's merge is validated.
    for on in resolution_dates(contract):
        try:
            terms = resolve(contract, on)
        except QuoteEngineError as exc:
            problems.append(str(exc))
            break
        if index is not None:
            for rc in terms.of_type(FormulaPrice, FxFormulaPrice):
                c = rc.clause
                names = (
                    [c.index_series]
                    if isinstance(c, FormulaPrice)
                    else [c.commodity_series, c.fx_series]
                )
                for name in names:
                    if name not in index:
                        problems.append(
                            f"{index_path}: series '{name}' named by clause {rc.id} "
                            "is not in the index file"
                        )
    problems += cross_check(contract, history, order)
    if order is not None and order.date < contract.base.effective:
        problems.append(
            f"{order_path}: order date {order.date} is before the contract effective date "
            f"{contract.base.effective}"
        )
    return list(dict.fromkeys(problems))  # de-duplicate, keep order


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)  # exits with code 2 on usage errors
    try:
        if args.command == "validate":
            problems = validate_files(args.contract, args.index, args.history, args.order)
            if problems:
                print("Validation found problems:", file=sys.stderr)
                for p in problems:
                    print(f"- {p}", file=sys.stderr)
                return 1
            print("OK")
            return 0
        output = cmd_quote(args) if args.command == "quote" else cmd_terms(args)
    except QuoteEngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
