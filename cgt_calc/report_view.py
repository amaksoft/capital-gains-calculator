"""Typed view of a capital gains report, ready for a template to print.

The calculation log names each event with a string key (``sell$FOO``,
``excess-reported-income-distribution$FOO``), and the report's figures need
rounding, counting and adding up before they can be printed. This module makes
every one of those decisions for the detailed report: it decodes the keys,
counts the events, keeps the running totals and rounds every figure exactly
where the report shows it rounded. (The terminal summary in ``render_text``
still reads the gift and spouse-transfer keys for itself.)

A template over the result is loops and substitutions. Every number here is a
``Decimal`` already rounded the way the report prints it, so formatting
(thousands separators, date formats) is all a renderer has left to decide.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from .exceptions import CalculationError
from .model import RuleType
from .util import round_decimal

if TYPE_CHECKING:
    import datetime as dt

    from .model import CalculationEntry, CapitalGainsReport
    from .stock_splits import StockSplitDetail


class EventKind(StrEnum):
    """Kind of capital gains event, decoded from its calculation log key."""

    DISPOSAL = "disposal"
    OPTION_GRANT = "option_grant"
    GIFT_CONNECTED = "gift_connected"
    GIFT_UNCONNECTED = "gift_unconnected"
    ACQUISITION = "acquisition"
    MANAGEMENT_FEE = "management_fee"
    SPIN_OFF = "spin_off"
    ERI = "eri"
    RENAME = "rename"
    SPLIT = "split"
    CAPITAL_DISTRIBUTION = "capital_distribution"
    TRANSFER_TO_SPOUSE = "transfer_to_spouse"
    EXEMPT = "exempt"


class Outcome(StrEnum):
    """What a disposal came to, once its gain is rounded to the penny."""

    GAIN = "gain"
    NIL = "nil"
    LOSS = "loss"
    CLOGGED_LOSS = "clogged_loss"


class IncomeKind(StrEnum):
    """Kind of income event, decoded from its calculation log key."""

    DIVIDEND = "dividend"
    INTEREST = "interest"
    INTEREST_TAX = "interest_tax"
    MISC_INCOME = "misc_income"
    ERI_DISTRIBUTION = "eri_distribution"


@dataclass(frozen=True)
class EriLineView:
    """Excess reported income added to the cost of one acquisition."""

    cost: Decimal
    # The units sold, matched with the acquisition, that carry the income.
    units: Decimal
    unit_price: Decimal
    date: dt.date


@dataclass(frozen=True)
class PendingEriView:
    """Excess reported income in a disposal's cost, before its distribution date."""

    period_end: dt.date
    distribution_date: dt.date


@dataclass(frozen=True)
class LineView:
    """One matching rule applied within an event."""

    rule: str
    quantity: Decimal
    new_quantity: Decimal
    is_gain: bool
    proceeds: Decimal | None = None
    cost: Decimal | None = None
    bnb_date: dt.date | None = None
    gain: Decimal | None = None
    amount: Decimal | None = None
    new_pool_cost: Decimal | None = None
    pool_per_unit: Decimal | None = None
    spin_off_source: str | None = None
    eris: tuple[EriLineView, ...] = ()
    pending_eris: tuple[PendingEriView, ...] = ()


@dataclass(frozen=True)
class EventView:
    """One symbol's events on one day, as the report presents them."""

    kind: EventKind
    symbol: str
    is_disposal: bool
    is_acquisition: bool
    is_gift: bool
    pool_units_left: bool
    quantity: Decimal
    fees: Decimal
    lines: tuple[LineView, ...]
    number: int | None = None
    proceeds: Decimal | None = None
    per_unit: Decimal | None = None
    cost: Decimal | None = None
    gain: Decimal | None = None
    outcome: Outcome | None = None
    gain_to_date: Decimal | None = None
    loss_to_date: Decimal | None = None
    gift_loss_to_date: Decimal | None = None
    base_cost_passed: Decimal | None = None
    eri_unit_price: Decimal | None = None
    renamed_to: str | None = None
    split: StockSplitDetail | None = None
    spin_off_source: str | None = None
    spin_off_dest: str | None = None
    pool_quantity: Decimal | None = None
    pool_cost: Decimal | None = None
    pool_per_unit: Decimal | None = None


@dataclass(frozen=True)
class DayView:
    """Capital gains events recorded on one day."""

    date: dt.date
    events: tuple[EventView, ...]


@dataclass(frozen=True)
class IncomeEventView:
    """One dividend, interest, interest tax, miscellaneous income or ERI event."""

    kind: IncomeKind
    number: int
    symbol: str
    amount: Decimal
    is_interest: bool
    origin: str | None = None
    tax_at_source: Decimal | None = None
    treaty_country: str | None = None
    treaty_rate: Decimal | None = None
    treaty_amount: Decimal | None = None
    unit_price: Decimal | None = None


@dataclass(frozen=True)
class IncomeDayView:
    """Income events recorded on one day."""

    date: dt.date
    events: tuple[IncomeEventView, ...]


@dataclass(frozen=True)
class SummaryView:
    """Capital gains totals for the whole report."""

    acquisition_count: int
    disposal_count: int
    disposal_proceeds: Decimal
    allowable_costs: Decimal
    total_gain: Decimal
    total_loss: Decimal
    gift_loss: Decimal
    net_gain: Decimal
    exempt_disposal_count: int
    exempt_disposal_proceeds: Decimal


@dataclass(frozen=True)
class IncomeSummaryView:
    """Dividend, interest and miscellaneous income totals for the whole report."""

    dividend_count: int
    interest_count: int
    interest_tax_count: int
    eri_count: int
    total_dividends: Decimal
    treaty_allowance: Decimal
    dividend_allowance: Decimal | None
    taxable_dividends: Decimal | None
    explains_dividend_tax_credit: bool
    uk_interest: Decimal
    foreign_interest: Decimal
    interest_tax: Decimal
    misc_income_count: int
    misc_income: Decimal
    explains_trading_allowance: bool
    eri_dividends: Decimal | None = None
    eri_interest: Decimal | None = None


@dataclass(frozen=True)
class DeeplyDiscountedView:
    """One disposal of a deeply discounted security, as the report states it."""

    date: dt.date
    symbol: str
    quantity: Decimal
    acquired: dt.date
    proceeds: Decimal
    cost: Decimal
    profit: Decimal
    # The loss, which gets no relief; None when there was none.
    loss: Decimal | None
    origin: str


@dataclass(frozen=True)
class AccruedReliefView:
    """Accrued interest paid on one purchase, and the relief it gives."""

    purchase_date: dt.date
    interest_date: dt.date | None
    symbol: str
    currency: str
    accrued: Decimal
    relief: Decimal
    origin: str


@dataclass(frozen=True)
class BondIncomeView:
    """Savings income from bonds the accrued income and discount rules change."""

    deeply_discounted: tuple[DeeplyDiscountedView, ...]
    accrued_reliefs: tuple[AccruedReliefView, ...]
    foreign_profit: Decimal
    uk_profit: Decimal
    foreign_relief: Decimal
    uk_relief: Decimal


@dataclass(frozen=True)
class FilingEntryView:
    """One whole-pound figure for a box on the return, beside its exact figure."""

    form: str
    box: str
    label: str
    value: str
    exact: str | None = None
    # False for a count, which is not an amount of money.
    is_money: bool = True


@dataclass(frozen=True)
class FilingSummaryView:
    """Whole-pound entries for the return, each traced to the exact figures."""

    entries: tuple[FilingEntryView, ...]
    notes: tuple[str, ...]


@dataclass(frozen=True)
class ReportView:
    """The whole report, ready to print."""

    title_period: str
    days: tuple[DayView, ...]
    income_days: tuple[IncomeDayView, ...]
    summary: SummaryView
    income_summary: IncomeSummaryView
    bond_income: BondIncomeView | None = None
    filing_summary: FilingSummaryView | None = None


# Event kind by log key prefix, in the order the report has always tested
# them: the first match wins.
_EVENT_PREFIXES: Final = (
    ("sell$", EventKind.DISPOSAL),
    ("buy$", EventKind.ACQUISITION),
    ("spin-off$", EventKind.SPIN_OFF),
    ("excess-reported-income$", EventKind.ERI),
    ("rename$", EventKind.RENAME),
    ("split$", EventKind.SPLIT),
    ("distribution$", EventKind.CAPITAL_DISTRIBUTION),
    ("transfer-to-spouse$", EventKind.TRANSFER_TO_SPOUSE),
    ("gift$", EventKind.GIFT_CONNECTED),
    ("gift-unconnected$", EventKind.GIFT_UNCONNECTED),
    ("exempt$", EventKind.EXEMPT),
    ("option$", EventKind.OPTION_GRANT),
)

_GIFT_KINDS: Final = frozenset({EventKind.GIFT_CONNECTED, EventKind.GIFT_UNCONNECTED})
_DISPOSAL_KINDS: Final = frozenset(
    {EventKind.DISPOSAL, EventKind.OPTION_GRANT, *_GIFT_KINDS}
)
_ACQUISITION_KINDS: Final = frozenset({EventKind.ACQUISITION, EventKind.MANAGEMENT_FEE})
# Events the report states in prose alone, with no list of matching rules.
_WITHOUT_LINES: Final = frozenset(
    {EventKind.RENAME, EventKind.SPLIT, EventKind.CAPITAL_DISTRIBUTION}
)

_UK_CURRENCY_CODE: Final = "GBP"


def _total(entries: list[CalculationEntry], attribute: str) -> Decimal:
    """Sum one attribute over the entries, in log order."""
    return sum((getattr(entry, attribute) for entry in entries), Decimal(0))


def _decode_event(key: str) -> tuple[EventKind, str]:
    """Return the event kind a log key names, and the symbol it carries."""
    for prefix, kind in _EVENT_PREFIXES:
        if key.startswith(prefix):
            return kind, key.split("$", maxsplit=1)[1]
    raise CalculationError(f"Unknown calculation log key: {key}")


def _decode_income(key: str) -> tuple[IncomeKind, str, str | None]:
    """Return the income kind a log key names, its symbol and its origin.

    Interest and interest tax are named after the currency they were paid in
    rather than the broker, which is why they read the part of the key before
    the ``$`` while the others read the part after it.
    """
    if key.startswith("dividend$"):
        return IncomeKind.DIVIDEND, key.split("$", maxsplit=1)[1], None
    if key.startswith("miscIncome"):
        return IncomeKind.MISC_INCOME, key.split("$", maxsplit=1)[1], None
    if key.startswith("interestTax"):
        currency = key.split("$", maxsplit=1)[0].removeprefix("interestTax")
        origin = "UK" if currency == _UK_CURRENCY_CODE else "Foreign"
        return IncomeKind.INTEREST_TAX, currency, origin
    if key.startswith("interestUK$"):
        return IncomeKind.INTEREST, key.split("$", maxsplit=1)[1], "UK"
    if key.startswith("interest"):
        return (
            IncomeKind.INTEREST,
            key.split("$", maxsplit=1)[0].removeprefix("interest"),
            "Foreign",
        )
    if key.startswith("excess-reported-income-distribution$"):
        return IncomeKind.ERI_DISTRIBUTION, key.split("$", maxsplit=1)[1], None
    raise CalculationError(f"Unknown income log key: {key}")


def _per_unit(amount: Decimal, quantity: Decimal) -> Decimal | None:
    """Price per unit, or None when there are no units to divide by."""
    if quantity == 0:
        return None
    return round_decimal(amount / quantity, 2)


def _build_line(entry: CalculationEntry, kind: EventKind) -> LineView:
    """Build the view of one matching rule within an event."""
    is_acquisition = kind in _ACQUISITION_KINDS
    spin_off = entry.spin_off
    shows_spin_off = spin_off is not None and (
        is_acquisition or kind is EventKind.SPIN_OFF
    )
    return LineView(
        rule=entry.rule_type.name.replace("_", " "),
        quantity=entry.quantity,
        new_quantity=entry.new_quantity,
        is_gain=entry.gain > 0,
        proceeds=round_decimal(entry.amount + entry.fees, 2),
        cost=round_decimal(entry.allowable_cost, 2),
        bnb_date=(
            entry.bed_and_breakfast_date_index
            if entry.rule_type is RuleType.BED_AND_BREAKFAST
            else None
        ),
        gain=round_decimal(entry.gain, 2),
        amount=round_decimal(-entry.amount, 2),
        new_pool_cost=round_decimal(entry.new_pool_cost, 2),
        pool_per_unit=_per_unit(entry.new_pool_cost, entry.new_quantity),
        spin_off_source=spin_off.source if shows_spin_off and spin_off else None,
        eris=tuple(
            EriLineView(
                cost=round_decimal(eri.price * units, 2),
                units=units,
                unit_price=round_decimal(eri.price, 4),
                date=eri.date,
            )
            for eri, units in entry.eri_units.items()
        )
        if is_acquisition
        else (),
        # A disposal from the pool names the ERI its cost carries before its
        # distribution date, whose rate the regulations leave unsettled.
        # An acquisition's Section 104 entry names none.
        pending_eris=tuple(
            PendingEriView(
                period_end=eri.date,
                distribution_date=eri.distribution_date,
            )
            for eri in entry.eris
        )
        if entry.rule_type is RuleType.SECTION_104
        else (),
    )


@dataclass
class _Totals:
    """Running counts and totals kept while walking the calculation log."""

    total_gain: Decimal = Decimal(0)
    total_loss: Decimal = Decimal(0)
    gift_loss: Decimal = Decimal(0)
    acquisitions: int = 0
    disposals: int = 0
    dividends: int = 0
    interests: int = 0
    interest_taxes: int = 0
    misc_incomes: int = 0
    eris: int = 0


def _with_disposal(
    event: EventView, entries: list[CalculationEntry], totals: _Totals
) -> EventView:
    """Add the proceeds, gain, outcome and running total of a disposal.

    Exempt disposals share the arithmetic but count towards nothing: an exempt
    asset is neither a chargeable disposal nor part of any total.
    """
    proceeds = round_decimal(_total(entries, "amount") + _total(entries, "fees"), 2)
    gain = round_decimal(_total(entries, "gain"), 2)
    event = replace(
        event,
        proceeds=proceeds,
        gain=gain,
        per_unit=(
            None
            if event.kind is EventKind.OPTION_GRANT
            else _per_unit(proceeds, event.quantity)
        ),
    )
    if event.is_disposal:
        totals.disposals += 1
        event = replace(event, number=totals.disposals)
    if gain > 0:
        if not event.is_disposal:
            return replace(event, outcome=Outcome.GAIN)
        totals.total_gain += gain
        return replace(event, outcome=Outcome.GAIN, gain_to_date=totals.total_gain)
    if gain == 0:
        return replace(event, outcome=Outcome.NIL)
    if event.kind is EventKind.GIFT_CONNECTED:
        totals.gift_loss -= gain
        return replace(
            event, outcome=Outcome.CLOGGED_LOSS, gift_loss_to_date=totals.gift_loss
        )
    if not event.is_disposal:
        return replace(event, outcome=Outcome.LOSS)
    totals.total_loss -= gain
    return replace(event, outcome=Outcome.LOSS, loss_to_date=totals.total_loss)


def _with_pool_after(event: EventView, entry: CalculationEntry) -> EventView:
    """Add the pool the event leaves behind, as the report states it."""
    return replace(
        event,
        pool_quantity=entry.new_quantity,
        pool_cost=round_decimal(entry.new_pool_cost, 2),
        pool_per_unit=_per_unit(entry.new_pool_cost, entry.new_quantity),
    )


def _with_kind_fields(
    event: EventView, entries: list[CalculationEntry], totals: _Totals
) -> EventView:
    """Add the fields only this kind of event carries."""
    kind = event.kind
    if event.is_disposal or kind is EventKind.EXEMPT:
        return _with_disposal(event, entries, totals)
    if kind is EventKind.RENAME:
        return replace(
            event,
            renamed_to=entries[0].renamed_to,
            cost=round_decimal(entries[0].allowable_cost, 2),
        )
    if kind is EventKind.SPLIT:
        return _with_pool_after(
            replace(event, split=entries[0].stock_split), entries[0]
        )
    if kind is EventKind.CAPITAL_DISTRIBUTION:
        # The cost is what came off the pool: the whole receipt unless the
        # pool had less cost than that left.
        return _with_pool_after(
            replace(event, cost=round_decimal(entries[0].allowable_cost, 2)),
            entries[0],
        )
    if kind is EventKind.TRANSFER_TO_SPOUSE:
        # Each line states the pool after it, so the event keeps the total alone.
        return replace(
            event,
            base_cost_passed=round_decimal(_total(entries, "allowable_cost"), 2),
        )
    # What is left states the cost the event added to the pool.
    cost = round_decimal(entries[0].allowable_cost, 2)
    if kind is EventKind.MANAGEMENT_FEE:
        return replace(event, cost=cost)
    if kind is EventKind.ACQUISITION:
        totals.acquisitions += 1
        return replace(
            event,
            cost=cost,
            number=totals.acquisitions,
            per_unit=_per_unit(cost, event.quantity),
        )
    if kind is EventKind.SPIN_OFF:
        spin_off = entries[0].spin_off
        assert spin_off is not None
        number = None
        if event.quantity > 0:
            totals.acquisitions += 1
            number = totals.acquisitions
        return replace(
            event,
            cost=cost,
            number=number,
            spin_off_source=spin_off.source,
            spin_off_dest=spin_off.dest,
        )
    return replace(
        event, cost=cost, eri_unit_price=round_decimal(entries[0].eris[0].price, 4)
    )


def _build_event(
    key: str, entries: list[CalculationEntry], totals: _Totals
) -> EventView:
    """Build the view of every entry logged for one symbol on one day."""
    kind, symbol = _decode_event(key)
    quantity = _total(entries, "quantity")
    if kind is EventKind.ACQUISITION and quantity <= 0:
        kind = EventKind.MANAGEMENT_FEE
    is_disposal = kind in _DISPOSAL_KINDS
    event = EventView(
        kind=kind,
        symbol=symbol,
        is_disposal=is_disposal,
        is_acquisition=kind in _ACQUISITION_KINDS,
        is_gift=kind in _GIFT_KINDS,
        pool_units_left=is_disposal
        or kind in {EventKind.EXEMPT, EventKind.TRANSFER_TO_SPOUSE},
        quantity=quantity,
        fees=round_decimal(_total(entries, "fees"), 2),
        lines=()
        if kind in _WITHOUT_LINES
        else tuple(_build_line(entry, kind) for entry in entries),
    )
    return _with_kind_fields(event, entries, totals)


def _build_events(
    key: str, entries: list[CalculationEntry], totals: _Totals
) -> tuple[EventView, ...]:
    """Build the views of one symbol's day, stating apart cost with no units.

    The calculation logs cost a day added with no units after the entries for
    the shares it bought, as an entry with no quantity, so that it reads as an
    entry of its own rather than as the fees of that purchase.
    """
    if key.startswith("buy$") and len(entries) > 1 and entries[-1].quantity == 0:
        return (
            _build_event(key, entries[:-1], totals),
            _build_event(key, entries[-1:], totals),
        )
    return (_build_event(key, entries, totals),)


def _build_income_event(
    key: str, entries: list[CalculationEntry], totals: _Totals
) -> IncomeEventView:
    """Build the view of one income event."""
    kind, symbol, origin = _decode_income(key)
    entry = entries[0]
    amount = round_decimal(entry.amount, 2)

    if kind is IncomeKind.DIVIDEND:
        dividend = entry.dividend
        assert dividend is not None
        totals.dividends += 1
        treaty = dividend.tax_treaty
        return IncomeEventView(
            kind=kind,
            number=totals.dividends,
            symbol=symbol,
            amount=amount,
            is_interest=dividend.is_interest,
            tax_at_source=round_decimal(-dividend.tax_at_source, 2),
            treaty_country=treaty.country if treaty is not None else None,
            treaty_rate=(
                round_decimal(100 * treaty.treaty_rate, 2)
                if treaty is not None
                else None
            ),
            treaty_amount=(
                round_decimal(dividend.tax_treaty_amount, 2)
                if treaty is not None
                else None
            ),
        )
    if kind is IncomeKind.ERI_DISTRIBUTION:
        eri = entry.eris[0]
        totals.eris += 1
        return IncomeEventView(
            kind=kind,
            number=totals.eris,
            symbol=symbol,
            amount=amount,
            is_interest=eri.is_interest,
            unit_price=round_decimal(eri.price, 4),
        )
    if kind is IncomeKind.INTEREST:
        totals.interests += 1
        number = totals.interests
    elif kind is IncomeKind.MISC_INCOME:
        totals.misc_incomes += 1
        number = totals.misc_incomes
    else:
        totals.interest_taxes += 1
        number = totals.interest_taxes
    return IncomeEventView(
        kind=kind,
        number=number,
        symbol=symbol,
        amount=amount,
        is_interest=False,
        origin=origin,
    )


def _origin(*, is_uk: bool) -> str:
    return "UK" if is_uk else "Foreign"


def _build_bond_income(report: CapitalGainsReport) -> BondIncomeView | None:
    """Build the bond income section, or None when there is nothing in it."""
    if not report.deeply_discounted_disposals and not report.accrued_income_reliefs:
        return None
    return BondIncomeView(
        deeply_discounted=tuple(
            DeeplyDiscountedView(
                date=disposal.date,
                symbol=disposal.symbol,
                quantity=disposal.quantity,
                acquired=disposal.acquired,
                proceeds=round_decimal(disposal.proceeds, 2),
                cost=round_decimal(disposal.cost, 2),
                profit=round_decimal(disposal.profit, 2),
                loss=(
                    round_decimal(disposal.cost - disposal.proceeds, 2)
                    if disposal.cost > disposal.proceeds
                    else None
                ),
                origin=_origin(is_uk=disposal.is_uk),
            )
            for disposal in report.deeply_discounted_disposals
        ),
        accrued_reliefs=tuple(
            AccruedReliefView(
                purchase_date=relief.purchase_date,
                interest_date=relief.interest_date,
                symbol=relief.symbol,
                currency=relief.currency,
                accrued=relief.accrued,
                relief=relief.relief,
                origin=_origin(is_uk=relief.is_uk),
            )
            for relief in report.accrued_income_reliefs
        ),
        foreign_profit=round_decimal(report.deeply_discounted_profit(uk=False), 2),
        uk_profit=round_decimal(report.deeply_discounted_profit(uk=True), 2),
        foreign_relief=round_decimal(report.accrued_income_relief(uk=False), 2),
        uk_relief=round_decimal(report.accrued_income_relief(uk=True), 2),
    )


# SA108 box numbers of the listed shares and securities section and of the
# losses carried forward, by tax year (the year it starts in), from the form
# for that year. They are renumbered from year to year, so a year not listed
# here gets no filing summary rather than another year's boxes.
# 2025: SA108 2026, page CG 2 boxes 23 to 27 and page CG 3 box 47.
_SA108_BOXES: Final = {
    2025: {
        "disposals": "23",
        "proceeds": "24",
        "costs": "25",
        "gains": "26",
        "losses": "27",
        "carried_forward": "47",
    },
}


def _whole(amount: Decimal) -> int:
    """Round to the nearest pound, a half pound up."""
    return int(amount.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _pounds(amount: Decimal | int) -> str:
    return f"{amount:,}"


def _build_filing_summary(
    report: CapitalGainsReport, summary: SummaryView, bond: BondIncomeView | None
) -> FilingSummaryView | None:
    """Build the whole-pound entries for the return.

    Proceeds, gains and losses are each the exact figure rounded to the
    nearest pound. Allowable costs are then derived from them, so that the
    entries reconcile as the return reads them (proceeds less costs equals
    gains less losses) rather than each being rounded on its own.
    """
    boxes = _SA108_BOXES.get(report.tax_year)
    if report.period_label() is not None or boxes is None:
        return None
    proceeds = _whole(summary.disposal_proceeds)
    gains = _whole(summary.total_gain)
    losses = _whole(summary.total_loss)
    costs = proceeds - gains + losses
    entries = [
        FilingEntryView(
            "SA108",
            boxes["disposals"],
            "Number of disposals",
            str(summary.disposal_count),
            is_money=False,
        ),
        FilingEntryView(
            "SA108",
            boxes["proceeds"],
            "Disposal proceeds",
            _pounds(proceeds),
            _pounds(summary.disposal_proceeds),
        ),
        FilingEntryView(
            "SA108",
            boxes["costs"],
            "Allowable costs (including purchase price)",
            _pounds(costs),
            _pounds(summary.allowable_costs),
        ),
        FilingEntryView(
            "SA108",
            boxes["gains"],
            "Gains in the year, before losses",
            _pounds(gains),
            _pounds(summary.total_gain),
        ),
        FilingEntryView(
            "SA108",
            boxes["losses"],
            "Losses in the year",
            _pounds(losses),
            _pounds(summary.total_loss),
        ),
    ]
    notes = [
        (
            f"Each figure in boxes {boxes['proceeds']}, {boxes['gains']} and "
            f"{boxes['losses']} is the exact figure beside it rounded to the "
            f"nearest pound. Box {boxes['costs']} is box {boxes['proceeds']} less "
            f"box {boxes['gains']} plus box {boxes['losses']}, so that the boxes "
            "reconcile; its exact figure is shown beside it."
        ),
    ]
    if losses > gains:
        entries.append(
            FilingEntryView(
                "SA108",
                boxes["carried_forward"],
                "Losses of this year available to carry forward",
                _pounds(losses - gains),
                _pounds(summary.total_loss - summary.total_gain),
            )
        )
        notes.append(
            f"Box {boxes['carried_forward']} is the total to carry forward, so "
            "add to this year's figure any unused losses of earlier years: those "
            "are not in this report."
        )
    if summary.gift_loss > 0:
        notes.append(
            "Losses on gifts to connected persons are not in these boxes: they "
            "can only be set against gains on disposals to the same person."
        )
    foreign_interest = report.total_foreign_interest
    foreign_relief = bond.foreign_relief if bond else Decimal(0)
    foreign_profit = bond.foreign_profit if bond else Decimal(0)
    if foreign_interest or foreign_relief or foreign_profit:
        column_b = foreign_interest - foreign_relief + foreign_profit
        entries += [
            FilingEntryView(
                "SA106",
                "",
                "Interest from overseas savings in this report",
                "",
                _pounds(foreign_interest),
            ),
        ]
        if foreign_relief:
            entries.append(
                FilingEntryView(
                    "SA106",
                    "",
                    "less accrued income relief",
                    "",
                    _pounds(-foreign_relief),
                )
            )
        if foreign_profit:
            entries.append(
                FilingEntryView(
                    "SA106",
                    "",
                    "add profit on deeply discounted securities",
                    "",
                    _pounds(foreign_profit),
                )
            )
        entries.append(
            FilingEntryView(
                "SA106",
                "column B",
                "Overseas savings income from this report",
                _pounds(_whole(column_b)),
                _pounds(column_b),
            )
        )
        notes.append(
            "SA106 column B is entered per country of source. The figure above is "
            "the total of the overseas savings income in this report; foreign tax "
            "on it goes in column C."
        )
    uk_relief = bond.uk_relief if bond else Decimal(0)
    uk_profit = bond.uk_profit if bond else Decimal(0)
    if uk_relief or uk_profit:
        entries.append(
            FilingEntryView(
                "SA101",
                "3",
                "UK deeply discounted securities profit less accrued income relief",
                _pounds(_whole(uk_profit - uk_relief)),
                _pounds(uk_profit - uk_relief),
            )
        )
    notes.append(
        "Dividends are not summarised here: whether each is from a UK or a "
        "foreign company, which decides where it is entered, is not established "
        "by this report."
    )
    return FilingSummaryView(entries=tuple(entries), notes=tuple(notes))


def build_report_view(report: CapitalGainsReport) -> ReportView:
    """Build the printable view of a finished report."""
    totals = _Totals()
    days = tuple(
        DayView(
            date=date,
            events=tuple(
                event
                for key, entries in symbols.items()
                for event in _build_events(key, entries, totals)
            ),
        )
        for date, symbols in report.calculation_log.items()
    )
    income_days = tuple(
        IncomeDayView(
            date=date,
            events=tuple(
                _build_income_event(key, entries, totals)
                for key, entries in symbols.items()
            ),
        )
        for date, symbols in report.calculation_log_yields.items()
    )
    eri_dividends = report.total_eri_amount(is_interest=False)
    eri_interest = report.total_eri_amount(is_interest=True)
    taxable_dividends = report.taxable_dividends()
    summary = SummaryView(
        acquisition_count=totals.acquisitions,
        disposal_count=totals.disposals,
        disposal_proceeds=report.disposal_proceeds,
        allowable_costs=report.allowable_costs,
        total_gain=round_decimal(totals.total_gain, 2),
        total_loss=round_decimal(totals.total_loss, 2),
        gift_loss=totals.gift_loss,
        net_gain=round_decimal(totals.total_gain - totals.total_loss, 2),
        exempt_disposal_count=report.exempt_disposal_count,
        exempt_disposal_proceeds=report.exempt_disposal_proceeds,
    )
    bond_income = _build_bond_income(report)
    return ReportView(
        title_period=report.title_period,
        days=days,
        income_days=income_days,
        summary=summary,
        income_summary=IncomeSummaryView(
            dividend_count=totals.dividends,
            interest_count=totals.interests,
            interest_tax_count=totals.interest_taxes,
            eri_count=totals.eris,
            total_dividends=round_decimal(report.total_dividends_amount(), 2),
            eri_dividends=(
                round_decimal(eri_dividends, 2) if eri_dividends > 0 else None
            ),
            treaty_allowance=round_decimal(
                report.total_dividend_taxes_in_tax_treaties_amount(), 2
            ),
            dividend_allowance=(
                round_decimal(report.dividend_allowance, 2)
                if report.dividend_allowance is not None
                else None
            ),
            taxable_dividends=(
                round_decimal(taxable_dividends, 2)
                if taxable_dividends is not None
                else None
            ),
            explains_dividend_tax_credit=report.explains_dividend_tax_credit(),
            uk_interest=report.total_uk_interest,
            foreign_interest=report.total_foreign_interest,
            eri_interest=(round_decimal(eri_interest, 2) if eri_interest > 0 else None),
            interest_tax=report.total_interest_tax,
            misc_income_count=totals.misc_incomes,
            misc_income=report.total_misc_income,
            explains_trading_allowance=report.explains_trading_allowance(),
        ),
        bond_income=bond_income,
        filing_summary=_build_filing_summary(report, summary, bond_income),
    )
