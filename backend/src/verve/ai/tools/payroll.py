"""The payroll tools: the asker's own payslips, and one payslip explained line by line.

Both read only the asker's own released payslips: nobody, HR included, reads someone else's pay
through the assistant. Their results are sensitive: they stay out of traces and logs.
"""

from typing import Final

from pydantic import Field

from verve.ai.tools.base import (
    Effect,
    Scope,
    Specialist,
    ToolArgs,
    ToolContext,
    ToolOutput,
    ToolValue,
)
from verve.ai.tools.references import MONTH, not_found, own_card, resolve_payslip
from verve.ai.tools.registry import tool
from verve.ai.tools.render import month_label, number, person, rupees
from verve.core.errors import NotFound
from verve.core.permissions import Permission
from verve.modules.payroll import payslips as payslip_service
from verve.modules.payroll.schemas import Payslip, PayslipLine, PayslipListItem

PAYSLIP_LIMIT: Final = 24
FY_PATTERN: Final = r"^FY[0-9]{4}-[0-9]{2}$"


class PayslipsArgs(ToolArgs):
    """The arguments of `list_my_payslips`."""

    fy: str | None = Field(
        default=None,
        pattern=FY_PATTERN,
        description="Only this financial year (April to March), such as FY2026-27.",
    )


class PayslipSummary(ToolValue):
    """One released payslip.

    Attributes:
        month: The month, as "September 2026".
        period: The month, as `2026-09`.
        fy: Its financial year.
        gross: Gross pay.
        deductions: Deductions.
        net: Net pay.
        paid_days: Paid days.
        lop_days: Loss-of-pay days.
    """

    month: str
    period: str
    fy: str
    gross: str
    deductions: str
    net: str
    paid_days: str
    lop_days: str

    def line(self) -> str:
        """Return the payslip on one line."""
        return (
            f"{self.month} ({self.fy}): gross {self.gross}, deductions {self.deductions}, "
            f"net {self.net}; {self.paid_days} paid days, {self.lop_days} loss-of-pay days."
        )


def payslip_summary(item: PayslipListItem) -> PayslipSummary:
    """Return a payslip as a summary line."""
    return PayslipSummary(
        month=month_label(item.period),
        period=item.period,
        fy=item.fy,
        gross=rupees(item.gross),
        deductions=rupees(item.deductions),
        net=rupees(item.net),
        paid_days=number(item.paid_days),
        lop_days=number(item.lop_days),
    )


class MyPayslips(ToolOutput):
    """The asker's released payslips, the newest month first.

    Attributes:
        owner_code: Whose payslips.
        payslips: The payslips.
    """

    owner_code: str
    payslips: list[PayslipSummary]

    def fact_lines(self) -> list[str]:
        """A count, then one line per payslip."""
        if not self.payslips:
            return ["You have no released payslips like that."]
        return [
            f"You have {len(self.payslips)} released payslips.",
            *(item.line() for item in self.payslips),
        ]

    def private_codes(self) -> list[str]:
        """Pay is private."""
        return [self.owner_code]


@tool(
    name="list_my_payslips",
    specialist=Specialist.PAYROLL,
    permission=Permission.COMPENSATION_READ,
    effect=Effect.READ,
    scope=Scope.PAY_READ_SELF,
    sensitive=True,
)
async def list_my_payslips(ctx: ToolContext, args: PayslipsArgs) -> MyPayslips:
    """List your released payslips, newest first: gross, deductions, net and paid days."""
    async with ctx.transaction() as session:
        me = await own_card(session, ctx)
        try:
            found, _ = await payslip_service.list_payslips(
                session,
                ctx.principal,
                employee_id=me.id,
                fy=args.fy,
                break_glass_reason=None,
                cursor=None,
                limit=PAYSLIP_LIMIT,
            )
        except NotFound as missing:
            raise not_found() from missing
    return MyPayslips(owner_code=me.code, payslips=[payslip_summary(item) for item in found])


class ExplainArgs(ToolArgs):
    """The arguments of `explain_payslip`."""

    month: str | None = Field(
        default=None,
        pattern=MONTH.pattern,
        description="The payslip's month, YYYY-MM; your latest payslip when left out.",
    )


class PayLine(ToolValue):
    """One line of a payslip, with how it was worked out.

    Attributes:
        kind: Earning, deduction or employer contribution.
        code: Its fixed code, such as `BASIC` or `TDS`.
        label: What the payslip shows.
        amount: The amount.
        basis: How it was worked out, as "name: value" pairs.
    """

    kind: str
    code: str
    label: str
    amount: str
    basis: list[str]

    def line(self) -> str:
        """Return the line and its basis on one line."""
        how = f"; {', '.join(self.basis)}" if self.basis else ""
        return f"{self.label} ({self.kind}): {self.amount}{how}."


def pay_line(line: PayslipLine) -> PayLine:
    """Return a payslip line in the tools' terms."""
    return PayLine(
        kind=line.kind.value,
        code=line.code,
        label=line.label,
        amount=rupees(line.amount),
        # The top-level facts only; the nested ones ("segments.0.base") repeat them per period.
        basis=[
            f"{name.replace('_', ' ')}: {value}"
            for name, value in line.basis.items()
            if "." not in name
        ],
    )


class TaxLine(ToolValue):
    """The year's income-tax projection behind the month's TDS.

    Attributes:
        projected_income: The year's projected taxable pay.
        standard_deduction: The standard deduction.
        taxable_income: Projected income less the deduction.
        slab_tax: Tax by the slabs.
        rebate: The rebate.
        marginal_relief: Marginal relief.
        surcharge: Surcharge.
        cess: Cess.
        annual_tax: The year's tax.
        tds_to_date: Tax deducted earlier this financial year.
        months_left: Months left to deduct the rest in, this one included.
        tds: This month's TDS.
    """

    projected_income: str
    standard_deduction: str
    taxable_income: str
    slab_tax: str
    rebate: str
    marginal_relief: str
    surcharge: str
    cess: str
    annual_tax: str
    tds_to_date: str
    months_left: int
    tds: str

    def lines(self) -> list[str]:
        """Return the projection as two lines: the tax worked out, then how it is spread."""
        return [
            f"Tax projection: projected income {self.projected_income}, standard deduction "
            f"{self.standard_deduction}, taxable income {self.taxable_income}, slab tax "
            f"{self.slab_tax}, rebate {self.rebate}, marginal relief {self.marginal_relief}, "
            f"surcharge {self.surcharge}, cess {self.cess}; tax for the year {self.annual_tax}.",
            f"TDS: {self.tds_to_date} deducted earlier this year; {self.tds} this month, with "
            f"{self.months_left} months left including this one.",
        ]


class PayslipExplained(ToolOutput):
    """One of the asker's payslips in full.

    Attributes:
        owner: Whose, as "Name (EMP-0042)".
        owner_code: Their code.
        payslip: The totals.
        structure: The salary structure used.
        working_days: Working days of the month at their office.
        monthly_ctc: A twelfth of their annual CTC.
        employer: The employer's contributions.
        lines: Earnings, deductions, then employer contributions.
        tax: The tax projection.
    """

    owner: str
    owner_code: str
    payslip: PayslipSummary
    structure: str
    working_days: str
    monthly_ctc: str
    employer: str
    lines: list[PayLine]
    tax: TaxLine

    def fact_lines(self) -> list[str]:
        """The totals, the month's basis, every line, then the tax projection."""
        return [
            f"Payslip of {self.owner} for {self.payslip.line()}",
            f"Salary structure {self.structure}; monthly CTC {self.monthly_ctc}; "
            f"{self.working_days} working days; employer contributions {self.employer}.",
            *(line.line() for line in self.lines),
            *self.tax.lines(),
        ]

    def named_codes(self) -> list[str]:
        """The owner."""
        return [self.owner_code]

    def private_codes(self) -> list[str]:
        """Pay is private."""
        return [self.owner_code]


@tool(
    name="explain_payslip",
    specialist=Specialist.PAYROLL,
    permission=Permission.COMPENSATION_READ,
    effect=Effect.READ,
    scope=Scope.PAY_READ_SELF,
    sensitive=True,
)
async def explain_payslip(ctx: ToolContext, args: ExplainArgs) -> PayslipExplained:
    """Explain one of your payslips line by line, with each line's basis and the tax projection."""
    async with ctx.transaction() as session:
        payslip_id = await resolve_payslip(session, ctx, args.month)
        payslip = await payslip_service.get_payslip(
            session, ctx.principal, payslip_id, break_glass_reason=None
        )
    return explained(payslip)


def explained(payslip: Payslip) -> PayslipExplained:
    """Return a payslip in the tools' terms."""
    tax = payslip.tax
    return PayslipExplained(
        owner=person(payslip.employee_name, payslip.employee_code),
        owner_code=payslip.employee_code,
        payslip=payslip_summary(payslip),
        structure=payslip.structure_name,
        working_days=number(payslip.working_days),
        monthly_ctc=rupees(payslip.monthly_ctc),
        employer=rupees(payslip.employer),
        lines=[pay_line(line) for line in payslip.lines],
        tax=TaxLine(
            projected_income=rupees(tax.projected_income),
            standard_deduction=rupees(tax.standard_deduction),
            taxable_income=rupees(tax.taxable_income),
            slab_tax=rupees(tax.slab_tax),
            rebate=rupees(tax.rebate),
            marginal_relief=rupees(tax.marginal_relief),
            surcharge=rupees(tax.surcharge),
            cess=rupees(tax.cess),
            annual_tax=rupees(tax.annual_tax),
            tds_to_date=rupees(tax.tds_to_date),
            months_left=tax.months_left,
            tds=rupees(tax.tds),
        ),
    )
