"""Deeply discounted securities, the accrued income scheme and the filing summary."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from cgt_calc.exceptions import InvalidTransactionError
from cgt_calc.model import ActionType, BrokerTransaction, CurrencyCode
from cgt_calc.parsers.schwab import SchwabParser
from cgt_calc.report_view import build_report_view
from tests.general.calc_test_data import transaction
from tests.general.test_calc import create_calculator, get_report

if TYPE_CHECKING:
    from pathlib import Path

GBP = CurrencyCode("GBP")
BILL = "BILL"
NOTE = "NOTE"


def _bond_buy(
    date: dt.date, symbol: str, quantity: int, price: str, accrued: str
) -> BrokerTransaction:
    """Build a purchase whose amount carries accrued interest beyond the price."""
    principal = quantity * Decimal(price)
    row = transaction(date, ActionType.BUY, symbol, quantity, float(price), 0, 0, GBP)
    row.fees = Decimal(accrued)
    row.amount = -(principal + Decimal(accrued))
    row.accrued_interest = Decimal(accrued)
    return row


def _deposit(date: dt.date, amount: int) -> BrokerTransaction:
    return transaction(
        date, ActionType.WIRE_FUNDS_RECEIVED, None, None, None, 0, amount, GBP
    )


def test_schwab_keeps_the_accrued_interest_of_a_bond_purchase(tmp_path: Path) -> None:
    """The part of a bond's amount beyond its price is recorded as accrued interest."""
    csv_file = tmp_path / "transactions.csv"
    csv_file.write_text(
        "Date,Action,Symbol,Description,Quantity,Price,Fees & Comm,Amount\n"
        '03/04/2024,Buy,99999ZZ00,US TREASURY NOTE,"20,000",$99.50,,'
        "-$20123.45\n"
    )

    (row,) = SchwabParser().load_from_file(csv_file)

    assert row.price == Decimal("0.995")
    assert row.accrued_interest == Decimal("223.45")
    # Folded into the fees as before, so a run without the scheme is unchanged.
    assert row.fees == Decimal("223.45")


def test_a_share_purchase_has_no_accrued_interest(tmp_path: Path) -> None:
    """Only a bond row has accrued interest split from its amount."""
    csv_file = tmp_path / "transactions.csv"
    csv_file.write_text(
        "Date,Action,Symbol,Description,Quantity,Price,Fees & Comm,Amount\n"
        "03/04/2024,Buy,FOO,FOO CORP,10,$150.00,,-$1500.00\n"
    )

    (row,) = SchwabParser().load_from_file(csv_file)

    assert row.accrued_interest is None


def _note_history() -> list[BrokerTransaction]:
    return [
        _deposit(dt.date(2025, 5, 1), 20000),
        _bond_buy(dt.date(2025, 5, 20), NOTE, 10000, "1.01", "150"),
        transaction(
            dt.date(2025, 6, 30), ActionType.INTEREST, NOTE, None, None, 0, 200, GBP
        ),
        transaction(
            dt.date(2025, 9, 1), ActionType.SELL, NOTE, 10000, 1.02, 0, 10200, GBP
        ),
    ]


def test_accrued_interest_is_left_out_of_the_cost_under_the_scheme() -> None:
    """TCGA 1992 s119: the cost is the price, and the accrued is income relief."""
    report = get_report(
        create_calculator(tax_year=2025, accrued_income_scheme=True), _note_history()
    )

    # 10,200 received less 10,100 paid for the security itself.
    assert report.capital_gain == Decimal("100.00")
    (relief,) = report.accrued_income_reliefs
    assert relief.interest_date == dt.date(2025, 6, 30)
    assert relief.relief == Decimal("150.00")
    assert report.accrued_income_relief(uk=True) == Decimal("150.00")
    # The interest itself is still reported gross; the relief is beside it.
    assert report.total_uk_interest == Decimal("200.00")


def test_accrued_interest_stays_in_the_cost_without_the_scheme() -> None:
    """Without the option the purchase is calculated exactly as before."""
    report = get_report(create_calculator(tax_year=2025), _note_history())

    # 10,200 received less 10,250 paid, accrued interest included.
    assert report.capital_loss == Decimal("-50.00")
    assert report.accrued_income_reliefs == []


def test_relief_falls_in_the_tax_year_of_the_next_interest_payment() -> None:
    """A purchase in one tax year gives relief in the year of its next interest."""
    history = [
        _deposit(dt.date(2025, 3, 1), 20000),
        _bond_buy(dt.date(2025, 3, 20), NOTE, 10000, "1.01", "150"),
        transaction(
            dt.date(2025, 6, 30), ActionType.INTEREST, NOTE, None, None, 0, 200, GBP
        ),
    ]

    earlier = get_report(
        create_calculator(tax_year=2024, accrued_income_scheme=True), history
    )
    later = get_report(
        create_calculator(tax_year=2025, accrued_income_scheme=True),
        [*history],
    )

    assert earlier.accrued_income_reliefs == []
    assert [r.relief for r in later.accrued_income_reliefs] == [Decimal("150.00")]


def test_no_relief_without_a_later_interest_payment() -> None:
    """The purchase is listed, but no relief is given without a payment."""
    history = [
        _deposit(dt.date(2025, 5, 1), 20000),
        _bond_buy(dt.date(2025, 5, 20), NOTE, 10000, "1.01", "150"),
    ]

    report = get_report(
        create_calculator(tax_year=2025, accrued_income_scheme=True), history
    )

    (relief,) = report.accrued_income_reliefs
    assert relief.interest_date is None
    assert report.accrued_income_relief(uk=True) == 0


def test_a_sale_with_accrued_interest_is_refused_under_the_scheme() -> None:
    """The seller's accrued income profit is not calculated, so it stops."""
    sale = transaction(
        dt.date(2025, 9, 1), ActionType.SELL, NOTE, 10000, 1.02, 0, 10250, GBP
    )
    sale.fees = Decimal(-50)
    sale.accrued_interest = Decimal(50)
    history = [*_note_history()[:3], sale]

    with pytest.raises(InvalidTransactionError, match="seller's side"):
        get_report(
            create_calculator(tax_year=2025, accrued_income_scheme=True), history
        )


def _bill_history(redeemed_for: int) -> list[BrokerTransaction]:
    return [
        _deposit(dt.date(2025, 5, 1), 20000),
        transaction(
            dt.date(2025, 5, 20), ActionType.BUY, BILL, 10000, 0.99, 0, -9900, GBP
        ),
        transaction(
            dt.date(2025, 8, 26),
            ActionType.SELL,
            BILL,
            10000,
            redeemed_for / 10000,
            0,
            redeemed_for,
            GBP,
        ),
    ]


def test_a_deeply_discounted_security_is_income_not_a_capital_gain() -> None:
    """ITTOIA 2005 s427 and s439; exempt from CGT as a QCB (TCGA 1992 s117(2AA))."""
    report = get_report(
        create_calculator(tax_year=2025, deeply_discounted_tickers=[BILL]),
        _bill_history(10000),
    )

    assert report.disposal_count == 0
    assert report.capital_gain == 0
    assert report.exempt_disposal_count == 1
    (disposal,) = report.deeply_discounted_disposals
    assert disposal.profit == Decimal(100)
    assert report.deeply_discounted_profit(uk=True) == Decimal(100)


def test_a_loss_on_a_deeply_discounted_security_gets_no_relief() -> None:
    """SAIM3080: the loss is recorded, the profit is nil."""
    report = get_report(
        create_calculator(tax_year=2025, deeply_discounted_tickers=[BILL]),
        _bill_history(9800),
    )

    (disposal,) = report.deeply_discounted_disposals
    assert disposal.profit == 0
    assert disposal.cost - disposal.proceeds == Decimal(100)
    assert report.capital_loss == 0


def test_a_disposal_that_would_need_to_choose_a_purchase_is_refused() -> None:
    """ITTOIA 2005 s439 identifies the purchase; cgt-calc does not guess it."""
    history = [
        _deposit(dt.date(2025, 5, 1), 20000),
        transaction(
            dt.date(2025, 5, 20), ActionType.BUY, BILL, 5000, 0.99, 0, -4950, GBP
        ),
        transaction(
            dt.date(2025, 5, 21), ActionType.BUY, BILL, 5000, 0.99, 0, -4950, GBP
        ),
        transaction(
            dt.date(2025, 8, 26), ActionType.SELL, BILL, 10000, 1, 0, 10000, GBP
        ),
    ]

    with pytest.raises(InvalidTransactionError, match="exactly one whole purchase"):
        get_report(
            create_calculator(tax_year=2025, deeply_discounted_tickers=[BILL]), history
        )


def test_filing_summary_reconciles_in_whole_pounds() -> None:
    """Box 24 less box 25 equals box 26 less box 27, after rounding."""
    history = [
        _deposit(dt.date(2025, 4, 10), 50000),
        transaction(
            dt.date(2025, 4, 20), ActionType.BUY, "AAA", 10, 100.3, 0, -1003, GBP
        ),
        transaction(
            dt.date(2025, 4, 20), ActionType.BUY, "BBB", 10, 100, 0, -1000, GBP
        ),
        transaction(
            dt.date(2025, 6, 2), ActionType.SELL, "AAA", 10, 120.6, 0, 1206, GBP
        ),
        transaction(
            dt.date(2025, 6, 2), ActionType.SELL, "BBB", 10, 90.45, 0, 904.5, GBP
        ),
    ]
    report = get_report(create_calculator(tax_year=2025), history)

    filing = build_report_view(report).filing_summary

    assert filing is not None
    boxes = {entry.box: entry for entry in filing.entries if entry.form == "SA108"}
    assert boxes["23"].value == "2"
    assert not boxes["23"].is_money

    def value(box: str) -> int:
        return int(boxes[box].value.replace(",", ""))

    assert value("24") - value("25") == value("26") - value("27")
    assert (value("24"), value("26"), value("27")) == (2111, 203, 96)
    assert "47" not in boxes
