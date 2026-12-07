"""Phase 8: command-line interface."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from quote_engine.cli import main
from quote_engine.loader import read_json

ROOT = Path(__file__).parent.parent
FIX = Path(__file__).parent / "fixtures"
FILES = [
    "--contract", str(FIX / "contract.json"),
    "--index", str(FIX / "index_series.json"),
    "--history", str(FIX / "order_history.json"),
]  # fmt: skip
QUOTE = ["quote", "--order", str(FIX / "order.json"), *FILES]


def test_quote_text(capsys):
    assert main(QUOTE) == 0
    out = capsys.readouterr().out
    assert "INR 28,956,242.00" in out
    assert out.rstrip().endswith("before ordering.")


def test_quote_json(capsys):
    assert main([*QUOTE, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["totals"]["net"] == "29397200.00"


def test_quote_date_override(capsys):
    assert main([*QUOTE, "--date", "2026-06-10", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["documents_in_force"] == ["MSA", "Amendment 1"]
    assert data["totals"]["net"] == "26779977.00"


def test_quote_what_if(capsys):
    assert main([*QUOTE, "--what-if", "HRC-2.5:200,300,400,420,600,780"]) == 0
    out = capsys.readouterr().out
    assert out.count("<- lowest per-unit") == 4
    assert "3.0% festive promotion" in out


def test_quote_expiry_warning_days(capsys):
    assert main([*QUOTE, "--expiry-warning-days", "10"]) == 0
    assert "expires 2026-12-10" not in capsys.readouterr().out


def test_what_if_unknown_item(capsys):
    assert main([*QUOTE, "--what-if", "NOPE:1"]) == 1
    assert "'NOPE' is not in contract items" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["quote", "--date", "18-11-2026"],
        ["quote", "--what-if", "HRC-2.5"],
        ["quote", "--what-if", "HRC-2.5:0"],
        ["quote", "--expiry-warning-days", "-1"],
        ["terms"],
        ["bogus"],
    ],
)
def test_usage_errors_exit_2(argv):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2


def test_missing_file_exit_1(capsys, tmp_path):
    argv = ["quote", "--order", str(tmp_path / "none.json"), *FILES]
    assert main(argv) == 1
    assert "none.json: file not found" in capsys.readouterr().err


def test_date_before_contract_exit_1(capsys):
    assert main([*QUOTE, "--date", "2025-06-01"]) == 1
    assert "before the base agreement" in capsys.readouterr().err


def test_terms(capsys):
    assert main(["terms", "--contract", str(FIX / "contract.json"), "--date", "2026-06-10"]) == 0
    lines = capsys.readouterr().out.splitlines()
    collar = next(ln for ln in lines if ln.strip().startswith("collar_pct"))
    premium = next(ln for ln in lines if ln.strip().startswith("premium_per_unit"))
    assert " 20 " in collar and "[from MSA]" in collar
    assert " 38 " in premium and "[from Amendment 1]" in premium


def test_validate_ok(capsys):
    argv = ["validate", *FILES, "--order", str(FIX / "order.json")]
    assert main(argv) == 0
    assert capsys.readouterr().out.strip() == "OK"


def test_validate_bad_contract(capsys, tmp_path):
    data = read_json(FIX / "contract.json")
    data["base"]["clauses"]["8.1"]["applies_to"] = ["GHOST"]
    data["base"]["clauses"]["7.1"]["index_series"] = "NOT_A_SERIES"
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(data, default=str), encoding="utf-8")
    assert main(["validate", "--contract", str(path)]) == 1
    assert "applies_to item 'GHOST'" in capsys.readouterr().err


def test_validate_missing_series(capsys, tmp_path):
    data = read_json(FIX / "contract.json")
    data["base"]["clauses"]["7.1"]["index_series"] = "NOT_A_SERIES"
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(data, default=str), encoding="utf-8")
    argv = ["validate", "--contract", str(path), "--index", str(FIX / "index_series.json")]
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert "series 'NOT_A_SERIES' named by clause 7.1" in err
    assert err.count("NOT_A_SERIES") == 1  # de-duplicated across dates


def test_validate_invalid_amendment_merge(capsys, tmp_path):
    data = read_json(FIX / "contract.json")
    data["amendments"][1]["changes"]["9.1"]["rebate_pct"] = 250
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(data, default=str), encoding="utf-8")
    assert main(["validate", "--contract", str(path)]) == 1
    err = capsys.readouterr().err
    assert "Amendment 2" in err and "clause 9.1" in err


def test_module_entry_point():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    proc = subprocess.run(
        [sys.executable, "-m", "quote_engine", *QUOTE, "--json"],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["rebates"][0]["rebate_total"] == "1233241.25"
