"""
Visions Talents — Rwanda Household Payroll Engine
Single source of truth for Rwanda RRA payroll calculations.
"""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

PAYE_THRESHOLD_1 = 60_000
PAYE_THRESHOLD_2 = 100_000
PAYE_THRESHOLD_3 = 200_000
PAYE_RATE_1  = Decimal("0.10")
PAYE_RATE_2  = Decimal("0.20")
PAYE_RATE_3  = Decimal("0.30")
PENSION_EMP  = Decimal("0.06")
PENSION_ER   = Decimal("0.08")
MATERNITY    = Decimal("0.003")
CBHI         = Decimal("0.005")

def _r(v): return int(v.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def calculate_paye(gross: int) -> int:
    if gross <= 0: return 0
    g = Decimal(gross); tax = Decimal("0")
    if g > PAYE_THRESHOLD_1:
        tax += (min(g, Decimal(PAYE_THRESHOLD_2)) - Decimal(PAYE_THRESHOLD_1)) * PAYE_RATE_1
    if g > PAYE_THRESHOLD_2:
        tax += (min(g, Decimal(PAYE_THRESHOLD_3)) - Decimal(PAYE_THRESHOLD_2)) * PAYE_RATE_2
    if g > PAYE_THRESHOLD_3:
        tax += (g - Decimal(PAYE_THRESHOLD_3)) * PAYE_RATE_3
    return _r(tax)

@dataclass
class PayrollResult:
    gross_salary: int; transport_cash: int; other_benefits: int
    terminal_benefits: int; use_rssb: bool
    total_gross: int = field(default=0, init=False)
    pension_employee: int = field(default=0, init=False)
    maternity_employee: int = field(default=0, init=False)
    paye: int = field(default=0, init=False)
    net_for_cbhi: int = field(default=0, init=False)
    cbhi: int = field(default=0, init=False)
    net_paid: int = field(default=0, init=False)
    pension_employer: int = field(default=0, init=False)
    maternity_employer: int = field(default=0, init=False)
    total_pension: int = field(default=0, init=False)
    total_maternity: int = field(default=0, init=False)
    total_to_declare: int = field(default=0, init=False)
    total_employer_cost: int = field(default=0, init=False)

    def __post_init__(self):
        tg = self.gross_salary + self.transport_cash + self.other_benefits
        self.total_gross = tg
        pe = _r(Decimal(tg) * PENSION_EMP) if self.use_rssb else 0
        self.pension_employee = pe
        mat_base = max(0, tg - self.terminal_benefits)
        me = _r(Decimal(mat_base) * MATERNITY)
        self.maternity_employee = me
        py = calculate_paye(tg)
        self.paye = py
        nc = tg - pe - me - py
        self.net_for_cbhi = nc
        cb = _r(Decimal(nc) * CBHI)
        self.cbhi = cb
        self.net_paid = nc - cb
        pr = _r(Decimal(tg - self.transport_cash) * PENSION_ER) if self.use_rssb else 0
        self.pension_employer = pr
        mr = _r(Decimal(mat_base) * MATERNITY)
        self.maternity_employer = mr
        self.total_pension = pe + pr
        self.total_maternity = me + mr
        self.total_to_declare = py + pe + pr + me + mr + cb
        self.total_employer_cost = self.net_paid + self.transport_cash + self.other_benefits + self.total_to_declare

    def to_dict(self):
        return {k: getattr(self, k) for k in [
            "gross_salary","transport_cash","other_benefits","terminal_benefits",
            "total_gross","pension_employee","maternity_employee","paye",
            "net_for_cbhi","cbhi","net_paid","pension_employer","maternity_employer",
            "total_pension","total_maternity","total_to_declare","total_employer_cost"]}

def calculate_from_gross(gross, transport=0, benefits=0, terminal=0, use_rssb=True):
    return PayrollResult(gross, transport, benefits, terminal, use_rssb)

def calculate_from_net(target_net, transport=0, benefits=0, terminal=0, use_rssb=True, tolerance=1, max_iterations=100):
    if target_net <= 0:
        raise ValueError(f"target_net must be positive, got {target_net}")
    lo, hi = target_net, target_net * 4
    for _ in range(max_iterations):
        mid = (lo + hi) // 2
        r = calculate_from_gross(mid, transport, benefits, terminal, use_rssb)
        diff = r.net_paid - target_net
        if abs(diff) <= tolerance: return r
        if diff < 0: lo = mid + 1
        else: hi = mid - 1
    final = calculate_from_gross((lo+hi)//2, transport, benefits, terminal, use_rssb)
    if abs(final.net_paid - target_net) <= tolerance * 2: return final
    raise ValueError(f"Solver failed: target={target_net}, best={final.net_paid}")

def calculate_payroll(input_type, salary_input, transport=0, benefits=0, terminal=0, use_rssb=True):
    if input_type not in ("net","gross"): raise ValueError(f"input_type must be net or gross")
    if salary_input < 0: raise ValueError("Salary cannot be negative")
    return calculate_from_net(salary_input, transport, benefits, terminal, use_rssb) if input_type=="net" else calculate_from_gross(salary_input, transport, benefits, terminal, use_rssb)

def aggregate_period_totals(results):
    return {"employee_count": len(results), "total_paye": sum(r.paye for r in results),
            "total_pension": sum(r.total_pension for r in results), "total_maternity": sum(r.total_maternity for r in results),
            "total_cbhi": sum(r.cbhi for r in results), "total_to_declare": sum(r.total_to_declare for r in results),
            "total_net_paid": sum(r.net_paid for r in results), "total_employer_cost": sum(r.total_employer_cost for r in results)}
