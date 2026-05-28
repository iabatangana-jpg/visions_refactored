"""
Unit tests for the Rwanda payroll engine.

Run with:  pytest backend/tests/unit/test_payroll_engine.py -v

Each test documents a specific RRA rule and verifies it numerically.
Tests are grouped by function so failures pinpoint exactly what broke.
"""

import pytest
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from app.core.payroll_engine import (
    calculate_paye,
    calculate_from_gross,
    calculate_from_net,
    calculate_payroll,
    aggregate_period_totals,
    PayrollResult,
)


# ═══════════════════════════════════════════════════════════════════════
# PAYE BRACKET TESTS
# ═══════════════════════════════════════════════════════════════════════

class TestPAYEBrackets:
    """
    RRA PAYE brackets:
      0       → 60,000   : 0%
      60,001  → 100,000  : 10%
      100,001 → 200,000  : 20%
      200,001+           : 30%
    """

    def test_zero_salary(self):
        assert calculate_paye(0) == 0

    def test_at_bottom_of_first_bracket(self):
        assert calculate_paye(1) == 0

    def test_at_top_of_zero_bracket(self):
        assert calculate_paye(60_000) == 0

    def test_boundary_60001(self):
        # 60,001 − 60,000 = 1 × 10% = 0.1 → rounds to 0
        assert calculate_paye(60_001) == 0

    def test_mid_10_percent_bracket(self):
        # gross = 80,000 → (80,000 − 60,000) × 10% = 2,000
        assert calculate_paye(80_000) == 2_000

    def test_at_top_of_10_percent_bracket(self):
        # gross = 100,000 → (100,000 − 60,000) × 10% = 4,000
        assert calculate_paye(100_000) == 4_000

    def test_mid_20_percent_bracket(self):
        # gross = 150,000 → 4,000 + (150,000 − 100,000) × 20% = 4,000 + 10,000 = 14,000
        assert calculate_paye(150_000) == 14_000

    def test_at_top_of_20_percent_bracket(self):
        # gross = 200,000 → 4,000 + (200,000 − 100,000) × 20% = 4,000 + 20,000 = 24,000
        assert calculate_paye(200_000) == 24_000

    def test_into_30_percent_bracket(self):
        # gross = 300,000 → 4,000 + 20,000 + (300,000 − 200,000) × 30% = 54,000
        assert calculate_paye(300_000) == 54_000

    def test_high_salary(self):
        # gross = 1,000,000 → 4,000 + 20,000 + (800,000 × 30%) = 264,000
        assert calculate_paye(1_000_000) == 264_000

    def test_negative_salary_returns_zero(self):
        # Negative salaries treated as zero
        assert calculate_paye(-1) == 0


# ═══════════════════════════════════════════════════════════════════════
# FULL PAYROLL CALCULATION FROM GROSS
# ═══════════════════════════════════════════════════════════════════════

class TestCalculateFromGross:
    """Tests for complete payroll calculation starting from gross salary."""

    def test_basic_300k_gross_with_rssb(self):
        r = calculate_from_gross(300_000, use_rssb=True)
        # Pension employee: 300,000 × 6% = 18,000
        assert r.pension_employee == 18_000
        # Maternity employee: 300,000 × 0.3% = 900
        assert r.maternity_employee == 900
        # PAYE: 4,000 + (100,000 × 20%) = 24,000 + (100,000 × 30%) = 54,000
        assert r.paye == 54_000
        # Net for CBHI: 300,000 − 18,000 − 900 − 54,000 = 227,100
        assert r.net_for_cbhi == 227_100
        # CBHI: 227,100 × 0.5% = 1,136 (rounded)
        assert r.cbhi == 1_136
        # Net paid: 227,100 − 1,136 = 225,964
        assert r.net_paid == 225_964
        # Pension employer: 300,000 × 8% = 24,000
        assert r.pension_employer == 24_000
        # Maternity employer: 300,000 × 0.3% = 900
        assert r.maternity_employer == 900
        # Total pension: 18,000 + 24,000 = 42,000
        assert r.total_pension == 42_000
        # Total maternity: 900 + 900 = 1,800
        assert r.total_maternity == 1_800

    def test_paye_only_no_rssb(self):
        r = calculate_from_gross(300_000, use_rssb=False)
        assert r.pension_employee == 0
        assert r.pension_employer == 0
        # No pension deducted so net_for_cbhi is higher
        assert r.net_for_cbhi == 300_000 - r.maternity_employee - r.paye

    def test_with_transport_pension_excludes_transport(self):
        """Pension employer is calculated on gross MINUS transport."""
        r = calculate_from_gross(300_000, transport=20_000, use_rssb=True)
        # Total gross includes transport: 320,000
        assert r.total_gross == 320_000
        # Pension employee: 320,000 × 6% = 19,200
        assert r.pension_employee == 19_200
        # Pension employer: (320,000 − 20,000) × 8% = 300,000 × 8% = 24,000
        assert r.pension_employer == 24_000

    def test_terminal_benefits_excluded_from_maternity(self):
        """
        RRA rule: terminal benefits are excluded from the maternity contribution base.
        Last payroll with 100,000 terminal benefits.
        """
        r = calculate_from_gross(300_000, terminal=100_000, use_rssb=True)
        # Maternity base: 300,000 − 100,000 = 200,000
        expected_mat = round(200_000 * 0.003)
        assert r.maternity_employee == expected_mat
        assert r.maternity_employer == expected_mat

    def test_zero_gross(self):
        r = calculate_from_gross(0)
        assert r.net_paid == 0
        assert r.total_to_declare == 0

    def test_total_to_declare_sum(self):
        r = calculate_from_gross(400_000, use_rssb=True)
        expected = r.paye + r.total_pension + r.total_maternity + r.cbhi
        assert r.total_to_declare == expected

    def test_to_dict_contains_all_keys(self):
        r = calculate_from_gross(300_000)
        d = r.to_dict()
        required_keys = [
            "gross_salary", "net_paid", "paye", "pension_employee",
            "pension_employer", "maternity_employee", "maternity_employer",
            "cbhi", "total_to_declare", "total_employer_cost"
        ]
        for key in required_keys:
            assert key in d, f"Missing key: {key}"


# ═══════════════════════════════════════════════════════════════════════
# REVERSE SOLVER (NET → GROSS)
# ═══════════════════════════════════════════════════════════════════════

class TestCalculateFromNet:
    """
    Tests for the binary search reverse solver.
    The fundamental invariant: calculate_from_net(N).net_paid ≈ N (±1 RWF)
    """

    def test_300k_net_round_trips(self):
        r = calculate_from_net(300_000)
        assert abs(r.net_paid - 300_000) <= 1

    def test_150k_net_round_trips(self):
        r = calculate_from_net(150_000)
        assert abs(r.net_paid - 150_000) <= 1

    def test_500k_net_round_trips(self):
        r = calculate_from_net(500_000)
        assert abs(r.net_paid - 500_000) <= 1

    def test_50k_net_below_paye_threshold(self):
        r = calculate_from_net(50_000)
        assert abs(r.net_paid - 50_000) <= 1

    def test_1_million_net_round_trips(self):
        r = calculate_from_net(1_000_000)
        assert abs(r.net_paid - 1_000_000) <= 1

    def test_with_transport(self):
        r = calculate_from_net(300_000, transport=25_000)
        assert abs(r.net_paid - 300_000) <= 1

    def test_paye_only_round_trips(self):
        r = calculate_from_net(300_000, use_rssb=False)
        assert abs(r.net_paid - 300_000) <= 1

    def test_with_terminal_benefits(self):
        r = calculate_from_net(300_000, terminal=80_000)
        assert abs(r.net_paid - 300_000) <= 1

    def test_gross_is_higher_than_net(self):
        """Gross must always exceed net (taxes are positive)."""
        r = calculate_from_net(300_000, use_rssb=True)
        assert r.gross_salary > 300_000

    def test_invalid_zero_raises(self):
        with pytest.raises(ValueError):
            calculate_from_net(0)

    def test_invalid_negative_raises(self):
        with pytest.raises(ValueError):
            calculate_from_net(-1000)

    @pytest.mark.parametrize("net", [
        60_000, 100_000, 200_000, 250_000, 300_000, 400_000, 600_000, 800_000
    ])
    def test_parametrized_round_trips(self, net):
        r = calculate_from_net(net)
        assert abs(r.net_paid - net) <= 1, \
            f"Round-trip failed for net={net}: got {r.net_paid}"


# ═══════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════

class TestCalculatePayroll:

    def test_net_input_dispatches_to_solver(self):
        r = calculate_payroll("net", 300_000)
        assert abs(r.net_paid - 300_000) <= 1

    def test_gross_input_dispatches_directly(self):
        r = calculate_payroll("gross", 365_000)
        assert r.gross_salary == 365_000

    def test_invalid_input_type(self):
        with pytest.raises(ValueError, match="input_type"):
            calculate_payroll("salary", 300_000)

    def test_negative_salary_raises(self):
        with pytest.raises(ValueError):
            calculate_payroll("net", -1)


# ═══════════════════════════════════════════════════════════════════════
# AGGREGATE TOTALS
# ═══════════════════════════════════════════════════════════════════════

class TestAggregatePeriodTotals:

    def test_three_employees_aggregate(self):
        results = [
            calculate_from_net(300_000, use_rssb=True),
            calculate_from_net(300_000, use_rssb=True),
            calculate_from_net(250_000, use_rssb=False),
        ]
        totals = aggregate_period_totals(results)

        assert totals["employee_count"] == 3
        assert totals["total_paye"] == sum(r.paye for r in results)
        assert totals["total_pension"] == sum(r.total_pension for r in results)
        assert totals["total_maternity"] == sum(r.total_maternity for r in results)
        assert totals["total_cbhi"] == sum(r.cbhi for r in results)
        expected_declare = sum(r.total_to_declare for r in results)
        assert totals["total_to_declare"] == expected_declare

    def test_empty_list(self):
        totals = aggregate_period_totals([])
        assert totals["employee_count"] == 0
        assert totals["total_to_declare"] == 0

    def test_single_employee(self):
        r = calculate_from_net(300_000)
        totals = aggregate_period_totals([r])
        assert totals["total_paye"] == r.paye
        assert totals["total_net_paid"] == r.net_paid


# ═══════════════════════════════════════════════════════════════════════
# KNOWN REFERENCE VALUES
# Tests against manually verified figures from Phase 3 document
# ═══════════════════════════════════════════════════════════════════════

class TestReferenceValues:
    """
    These are the canonical reference values.
    If ANY of these fail, the engine has a regression and MUST NOT be deployed.
    """

    def test_demo_employee_300k_net_paye_rssb(self):
        """
        Grace's demo employees: 300,000 RWF net, PAYE + RSSB.
        These are the values shown throughout the application.
        """
        r = calculate_from_net(300_000, use_rssb=True)
        # Gross should be approximately 365,000 (±500 RWF tolerance)
        assert 364_000 <= r.gross_salary <= 366_000, \
            f"Gross out of range: {r.gross_salary}"
        # Net must round-trip exactly
        assert abs(r.net_paid - 300_000) <= 1
        # Total to declare should be in the expected range
        assert 70_000 <= r.total_to_declare <= 80_000, \
            f"Total declare out of range: {r.total_to_declare}"

    def test_tax_never_exceeds_gross(self):
        """Sanity: total taxes can never exceed gross salary."""
        for net in [50_000, 100_000, 300_000, 1_000_000]:
            r = calculate_from_net(net, use_rssb=True)
            assert r.total_to_declare < r.total_gross, \
                f"Taxes {r.total_to_declare} exceed gross {r.total_gross}"

    def test_net_always_less_than_gross(self):
        """Sanity: net paid always less than gross (after deductions)."""
        for net in [50_000, 100_000, 300_000, 500_000]:
            r = calculate_from_net(net, use_rssb=True)
            assert r.net_paid < r.total_gross

    def test_employer_cost_exceeds_net_paid(self):
        """Total employer cost is always more than what employee receives."""
        r = calculate_from_net(300_000, use_rssb=True)
        assert r.total_employer_cost > r.net_paid

    def test_paye_only_cheaper_than_rssb(self):
        """PAYE-only declaration costs less than PAYE+RSSB (no pension)."""
        paye_only = calculate_from_net(300_000, use_rssb=False)
        paye_rssb  = calculate_from_net(300_000, use_rssb=True)
        assert paye_only.total_to_declare < paye_rssb.total_to_declare
