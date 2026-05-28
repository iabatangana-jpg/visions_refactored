"""
Visions Talents — Ishema Export Service
=========================================
Generates the exact Excel annexure file that RRA's Ishema portal accepts.

Column mapping follows the official Ishema template:
  FAMILY NAME | OTHER NAME | RSSB NUMBER | NID OR PASSPORT |
  EMPLOYEE CATEGORY | IS EMPLOYEE A RAMA MEMBER |
  BASIC SALARY | TRANSPORT BENEFIT IN KIND | HOUSE BENEFIT IN KIND |
  OTHER BENEFIT IN KIND | TRANSPORT CASH ALLOWANCES | HOUSE CASH ALLOWANCES |
  OTHER CASH ALLOWANCES | LUMPSUM TRANSPORT | OTHER MEDICAL DEDUCTIONS |
  TERMINAL BENEFIT END CONTRACT | RETIREMENT BENEFITS |
  EJO-HEZA CONTRIBUTION | OTHER PENSION FUNDS

Rules:
  - PAYE only:   basic salary goes in OTHER CASH ALLOWANCES (not BASIC SALARY)
  - PAYE + RSSB: basic salary goes in BASIC SALARY
  - Employee category is always P (Permanent) for household employees
  - RAMA member is always N for household employers
  - All unused columns are 0
"""

import io
from dataclasses import dataclass
from typing import List, Optional

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False


# ── Column definitions ────────────────────────────────────────────────────────

ISHEMA_COLUMNS = [
    "FAMILY NAME",
    "OTHER NAME",
    "RSSB NUMBER",
    "NID OR PASSPORT",
    "EMPLOYEE CATEGORY",      # Always P
    "IS EMPLOYEE A RAMA MEMBER",  # Always N
    "BASIC SALARY",
    "TRANSPORT BENEFIT IN KIND",
    "HOUSE BENEFIT IN KIND",
    "OTHER BENEFIT IN KIND",
    "TRANSPORT CASH ALLOWANCES",
    "HOUSE CASH ALLOWANCES",
    "OTHER CASH ALLOWANCES",
    "LUMPSUM TRANSPORT",
    "OTHER MEDICAL DEDUCTIONS",
    "TERMINAL BENEFIT END CONTRACT",
    "RETIREMENT BENEFITS",
    "EJO-HEZA CONTRIBUTION",
    "OTHER PENSION FUNDS",
]

COL_FAMILY_NAME     = 0
COL_OTHER_NAME      = 1
COL_RSSB            = 2
COL_NID             = 3
COL_CATEGORY        = 4
COL_RAMA            = 5
COL_BASIC_SALARY    = 6
COL_TRANSPORT_KIND  = 7
COL_HOUSE_KIND      = 8
COL_OTHER_KIND      = 9
COL_TRANSPORT_CASH  = 10
COL_HOUSE_CASH      = 11
COL_OTHER_CASH      = 12
COL_LUMPSUM         = 13
COL_MEDICAL         = 14
COL_TERMINAL        = 15
COL_RETIREMENT      = 16
COL_EJO_HEZA        = 17
COL_OTHER_PENSION   = 18


@dataclass
class IshemaEmployee:
    """Data needed to generate one row in the Ishema annexure."""
    family_name:        str
    other_name:         str
    nid:                str
    rssb_number:        Optional[str]
    gross_salary:       int
    transport_cash:     int
    other_benefits:     int
    terminal_benefits:  int
    declaration_scope:  str   # "paye_only" or "paye_rssb"


def _ishema_row(emp: IshemaEmployee) -> list:
    """
    Build one Ishema annexure row for an employee.
    The key rule: PAYE-only declarations put the basic salary
    in OTHER CASH ALLOWANCES, not BASIC SALARY.
    """
    row = [""] * len(ISHEMA_COLUMNS)

    row[COL_FAMILY_NAME]  = emp.family_name.upper()
    row[COL_OTHER_NAME]   = emp.other_name
    row[COL_RSSB]         = emp.rssb_number or ""
    row[COL_NID]          = emp.nid
    row[COL_CATEGORY]     = "P"     # Permanent
    row[COL_RAMA]         = "N"     # Not a RAMA member

    if emp.declaration_scope == "paye_only":
        # PAYE only: salary goes in OTHER CASH ALLOWANCES
        row[COL_BASIC_SALARY]  = 0
        row[COL_OTHER_CASH]    = emp.gross_salary
    else:
        # PAYE + RSSB: salary goes in BASIC SALARY
        row[COL_BASIC_SALARY]  = emp.gross_salary
        row[COL_OTHER_CASH]    = 0

    row[COL_TRANSPORT_CASH] = emp.transport_cash
    row[COL_TERMINAL]       = emp.terminal_benefits

    # All other columns are 0
    for i in [COL_TRANSPORT_KIND, COL_HOUSE_KIND, COL_OTHER_KIND,
              COL_HOUSE_CASH, COL_LUMPSUM, COL_MEDICAL,
              COL_RETIREMENT, COL_EJO_HEZA, COL_OTHER_PENSION]:
        if row[i] == "":
            row[i] = 0

    return row


def generate_ishema_excel(
    employees:          List[IshemaEmployee],
    period_year:        int,
    period_month:       int,
    employer_name:      str,
    declaration_scope:  str,
) -> bytes:
    """
    Generate the Ishema Excel annexure file and return it as bytes.
    The caller saves this to S3 or sends it as a download.

    Returns bytes so it can be:
      - Saved to S3: s3.put_object(Body=generate_ishema_excel(...))
      - Sent as download: Response(content=..., media_type="application/vnd.openxmlformats...")
    """
    if not HAS_OPENPYXL:
        raise ImportError("openpyxl is required: pip install openpyxl")

    wb = Workbook()
    ws = wb.active
    ws.title = f"Payroll {period_year}-{period_month:02d}"

    # ── Header row styling ──────────────────────────────────────────
    header_font    = Font(bold=True, color="FFFFFF", size=10)
    header_fill    = PatternFill("solid", fgColor="006020")   # Visions Talents dark green
    header_align   = Alignment(horizontal="center", vertical="center", wrap_text=True)
    border_side    = Side(style="thin", color="CCCCCC")
    cell_border    = Border(left=border_side, right=border_side, bottom=border_side)

    for col_idx, col_name in enumerate(ISHEMA_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=col_name)
        cell.font      = header_font
        cell.fill      = header_fill
        cell.alignment = header_align
        cell.border    = cell_border

    ws.row_dimensions[1].height = 40

    # ── Data rows ───────────────────────────────────────────────────
    alt_fill = PatternFill("solid", fgColor="F0FEF0")   # very light green for alternating rows
    num_align = Alignment(horizontal="right")

    for row_idx, emp in enumerate(employees, start=2):
        row_data = _ishema_row(emp)
        fill = alt_fill if row_idx % 2 == 0 else None

        for col_idx, value in enumerate(row_data, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.border = cell_border
            if fill:
                cell.fill = fill
            # Right-align numeric columns
            if col_idx > 6:
                cell.alignment = num_align

    # ── Column widths ───────────────────────────────────────────────
    col_widths = [
        18, 16, 14, 18, 10, 10,   # Name, RSSB, NID, Cat, RAMA
        16, 14, 14, 14, 14, 14,   # Salary columns
        14, 14, 14, 16, 14, 14, 14
    ]
    for col_idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    # ── Metadata tab ────────────────────────────────────────────────
    meta = wb.create_sheet("Info")
    meta["A1"] = "Generated by"
    meta["B1"] = "Visions Talents Payroll Platform"
    meta["A2"] = "Employer"
    meta["B2"] = employer_name
    meta["A3"] = "Period"
    meta["B3"] = f"{period_year}-{period_month:02d}"
    meta["A4"] = "Declaration scope"
    meta["B4"] = "PAYE + RSSB contributions" if declaration_scope == "paye_rssb" else "PAYE only"
    meta["A5"] = "Employee count"
    meta["B5"] = len(employees)

    # ── Save to bytes ────────────────────────────────────────────────
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer.read()


def generate_ishema_filename(
    employer_name: str,
    period_year:   int,
    period_month:  int,
) -> str:
    """Generate a clean filename for the Ishema Excel file."""
    safe_name = employer_name.replace(" ", "_").replace("/", "_")[:30]
    return f"Ishema_{safe_name}_{period_year}_{period_month:02d}.xlsx"
