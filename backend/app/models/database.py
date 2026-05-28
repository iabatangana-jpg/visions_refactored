"""
Visions Talents — Database Models
===================================
SQLAlchemy ORM models for all tables.
These are the exact tables Alembic will create in PostgreSQL.

Tables:
  employers          — employer accounts and profile (Phase 1)
  employees          — household employees (Phase 2)
  payroll_periods    — one row per employer per month
  payroll_records    — one row per employee per payroll period
  notifications      — notification log
  monthly_reviews    — employer responses to monthly review prompts
  audit_logs         — append-only record of every write operation
  tax_configurations — RRA tax rates (allows updating without code change)
"""

from datetime import datetime, date
from sqlalchemy import (
    Column, Integer, String, Boolean, Date, DateTime,
    Numeric, Text, ForeignKey, Index, Enum as SAEnum
)
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.sql import func

Base = declarative_base()


# ── Employers ────────────────────────────────────────────────────────────────

class Employer(Base):
    __tablename__ = "employers"

    id                   = Column(Integer, primary_key=True, index=True)
    email                = Column(String(255), unique=True, nullable=False, index=True)
    password_hash        = Column(String(255), nullable=False)
    full_name            = Column(String(100), nullable=False)
    phone_number         = Column(String(30))
    role                 = Column(String(20), default="employer", nullable=False)  # employer | operator

    # Phase 1 — Declaration type
    declaration_type     = Column(String(30))   # household_only | personal_income | both
    income_source        = Column(String(20))   # worldwide | from_abroad | from_rwanda
    declaration_scope    = Column(String(20))   # paye_only | paye_rssb

    # Phase 1 — TIN
    has_tin              = Column(Boolean, default=False)
    tin_type             = Column(String(20))   # personal | business
    tin_number_encrypted = Column(String(500))  # encrypted at rest

    # Phase 1 — RSSB
    has_worked_in_rwanda = Column(Boolean, default=False)
    has_been_on_payroll  = Column(Boolean, default=False)
    rssb_number_encrypted= Column(String(500))  # encrypted at rest

    # Phase 1 — Ishema
    ishema_history       = Column(String(20))   # used_before | has_unused | none
    ishema_phone         = Column(String(30))

    # ID document
    id_document_type     = Column(String(20))   # national_id | passport
    id_document_key      = Column(String(500))  # S3 key

    # Personal income (optional)
    personal_income_currency = Column(String(10))
    personal_income_net      = Column(Numeric(15, 2))

    # Ishema permission (set by operators)
    ishema_permission    = Column(String(20), default="operator_only")

    # Account status
    is_active            = Column(Boolean, default=True)
    email_verified       = Column(Boolean, default=False)
    onboarding_status    = Column(String(20), default="incomplete")  # incomplete | active
    onboarding_step      = Column(Integer, default=1)

    # Timestamps
    created_at           = Column(DateTime(timezone=True), server_default=func.now())
    updated_at           = Column(DateTime(timezone=True), onupdate=func.now())
    last_login_at        = Column(DateTime(timezone=True))

    # Relationships
    employees            = relationship("Employee", back_populates="employer", cascade="all, delete-orphan")
    payroll_periods      = relationship("PayrollPeriod", back_populates="employer")
    notifications        = relationship("Notification", back_populates="employer")
    monthly_reviews      = relationship("MonthlyReview", back_populates="employer")
    audit_logs           = relationship("AuditLog", back_populates="employer")

    def __repr__(self):
        return f"<Employer id={self.id} email={self.email[:10]}...>"


# ── Employees ────────────────────────────────────────────────────────────────

class Employee(Base):
    __tablename__ = "employees"

    id                   = Column(Integer, primary_key=True, index=True)
    employer_id          = Column(Integer, ForeignKey("employers.id", ondelete="CASCADE"), nullable=False, index=True)

    # Identity
    family_name          = Column(String(100), nullable=False)
    other_name           = Column(String(100), nullable=False)
    nid_encrypted        = Column(String(500), nullable=False)  # encrypted at rest
    doc_type             = Column(String(20), default="national_id")
    nid_document_key     = Column(String(500))   # S3 key for uploaded ID scan

    # RSSB
    has_rssb             = Column(Boolean, default=False)
    rssb_number_encrypted= Column(String(500))   # encrypted at rest

    # Salary
    input_type           = Column(String(10), default="net")   # net | gross
    net_salary           = Column(Numeric(15, 2))
    gross_salary         = Column(Numeric(15, 2))
    transport_cash       = Column(Numeric(15, 2), default=0)
    other_benefits       = Column(Numeric(15, 2), default=0)

    # Employment dates
    start_date           = Column(Date, nullable=False)
    termination_date     = Column(Date)
    terminal_benefits    = Column(Numeric(15, 2), default=0)
    termination_reason   = Column(String(30))

    # Status
    status               = Column(String(20), default="active")  # active | terminated

    notes                = Column(Text)

    # Timestamps
    created_at           = Column(DateTime(timezone=True), server_default=func.now())
    updated_at           = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    employer             = relationship("Employer", back_populates="employees")
    payroll_records      = relationship("PayrollRecord", back_populates="employee")

    # Ensure no duplicate NID per employer
    __table_args__ = (
        Index("ix_employees_employer_status", "employer_id", "status"),
    )

    def __repr__(self):
        return f"<Employee id={self.id} {self.family_name} {self.other_name}>"


# ── Payroll periods ───────────────────────────────────────────────────────────

class PayrollPeriod(Base):
    """One row per employer per month — tracks the overall payroll run."""
    __tablename__ = "payroll_periods"

    id                   = Column(Integer, primary_key=True)
    employer_id          = Column(Integer, ForeignKey("employers.id"), nullable=False, index=True)
    period_year          = Column(Integer, nullable=False)
    period_month         = Column(Integer, nullable=False)   # 1-12

    # Status progression
    status               = Column(String(20), default="draft")
    # draft → calculated → declared

    # Declaration totals (denormalised for quick reporting)
    total_net_paid       = Column(Numeric(15, 2), default=0)
    total_transport      = Column(Numeric(15, 2), default=0)
    total_benefits       = Column(Numeric(15, 2), default=0)
    total_paye           = Column(Numeric(15, 2), default=0)
    total_pension        = Column(Numeric(15, 2), default=0)
    total_maternity      = Column(Numeric(15, 2), default=0)
    total_cbhi           = Column(Numeric(15, 2), default=0)
    total_to_declare     = Column(Numeric(15, 2), default=0)
    total_employer_cost  = Column(Numeric(15, 2), default=0)
    employee_count       = Column(Integer, default=0)

    # Declaration tracking
    declaration_scope    = Column(String(20))   # paye_only | paye_rssb
    declared_at          = Column(DateTime(timezone=True))
    ishema_file_key      = Column(String(500))  # S3 key of generated Excel file

    # Timestamps
    created_at           = Column(DateTime(timezone=True), server_default=func.now())
    updated_at           = Column(DateTime(timezone=True), onupdate=func.now())

    # Relationships
    employer             = relationship("Employer", back_populates="payroll_periods")
    records              = relationship("PayrollRecord", back_populates="period", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_payroll_periods_employer_period", "employer_id", "period_year", "period_month", unique=True),
    )


# ── Payroll records ───────────────────────────────────────────────────────────

class PayrollRecord(Base):
    """One row per employee per payroll period — the actual calculated figures."""
    __tablename__ = "payroll_records"

    id                    = Column(Integer, primary_key=True)
    period_id             = Column(Integer, ForeignKey("payroll_periods.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id           = Column(Integer, ForeignKey("employees.id"), nullable=False)

    # Input used
    input_type            = Column(String(10))
    salary_input          = Column(Numeric(15, 2))
    transport_cash        = Column(Numeric(15, 2), default=0)
    other_benefits        = Column(Numeric(15, 2), default=0)
    terminal_benefits     = Column(Numeric(15, 2), default=0)

    # Computed values (from payroll engine)
    gross_salary          = Column(Numeric(15, 2))
    total_gross           = Column(Numeric(15, 2))
    pension_employee      = Column(Numeric(15, 2), default=0)
    maternity_employee    = Column(Numeric(15, 2), default=0)
    paye                  = Column(Numeric(15, 2), default=0)
    cbhi                  = Column(Numeric(15, 2), default=0)
    net_paid              = Column(Numeric(15, 2))
    pension_employer      = Column(Numeric(15, 2), default=0)
    maternity_employer    = Column(Numeric(15, 2), default=0)
    total_to_declare      = Column(Numeric(15, 2), default=0)
    total_employer_cost   = Column(Numeric(15, 2), default=0)

    # Timestamps
    created_at            = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    period                = relationship("PayrollPeriod", back_populates="records")
    employee              = relationship("Employee", back_populates="payroll_records")


# ── Notifications ─────────────────────────────────────────────────────────────

class Notification(Base):
    __tablename__ = "notifications"

    id          = Column(Integer, primary_key=True)
    employer_id = Column(Integer, ForeignKey("employers.id", ondelete="CASCADE"), nullable=False, index=True)
    type        = Column(String(30), nullable=False)   # monthly | deadline | success | danger
    title       = Column(String(200), nullable=False)
    message     = Column(Text, nullable=False)
    is_read     = Column(Boolean, default=False)
    created_at  = Column(DateTime(timezone=True), server_default=func.now())

    employer    = relationship("Employer", back_populates="notifications")

    __table_args__ = (
        Index("ix_notifications_employer_read", "employer_id", "is_read"),
    )


# ── Monthly reviews ───────────────────────────────────────────────────────────

class MonthlyReview(Base):
    """Records employer responses to the monthly information review prompt."""
    __tablename__ = "monthly_reviews"

    id           = Column(Integer, primary_key=True)
    employer_id  = Column(Integer, ForeignKey("employers.id", ondelete="CASCADE"), nullable=False, index=True)
    period       = Column(String(7), nullable=False)   # e.g. "2026-03"
    response     = Column(String(20), nullable=False)  # no_changes | changes_reported
    responded_at = Column(DateTime(timezone=True), server_default=func.now())

    employer     = relationship("Employer", back_populates="monthly_reviews")

    __table_args__ = (
        Index("ix_monthly_reviews_employer_period", "employer_id", "period", unique=True),
    )


# ── Audit log ─────────────────────────────────────────────────────────────────

class AuditLog(Base):
    """
    Append-only record of every write operation.
    Never delete rows from this table.
    Required for compliance with Rwanda Data Protection Law.
    """
    __tablename__ = "audit_logs"

    id           = Column(Integer, primary_key=True)
    employer_id  = Column(Integer, ForeignKey("employers.id"), nullable=True, index=True)
    action       = Column(String(100), nullable=False)   # e.g. "employee.create", "payroll.calculate"
    entity_type  = Column(String(50))                    # e.g. "employee", "payroll_period"
    entity_id    = Column(Integer)
    detail       = Column(Text)                          # JSON summary of what changed
    ip_address   = Column(String(45))
    performed_at = Column(DateTime(timezone=True), server_default=func.now())

    employer     = relationship("Employer", back_populates="audit_logs")

    __table_args__ = (
        Index("ix_audit_logs_employer_action", "employer_id", "action"),
        Index("ix_audit_logs_performed_at", "performed_at"),
    )


# ── Tax configuration ─────────────────────────────────────────────────────────

class TaxConfiguration(Base):
    """
    Stores RRA tax rates so they can be updated without a code deployment.
    When RRA changes rates, an operator updates this table and the
    payroll engine reads from it.
    """
    __tablename__ = "tax_configurations"

    id                    = Column(Integer, primary_key=True)
    effective_from        = Column(Date, nullable=False)
    effective_to          = Column(Date)  # NULL = currently active
    pension_employee_rate = Column(Numeric(6, 5), default=0.06000)
    pension_employer_rate = Column(Numeric(6, 5), default=0.08000)
    maternity_rate        = Column(Numeric(6, 5), default=0.00300)
    cbhi_rate             = Column(Numeric(6, 5), default=0.00500)
    paye_bracket_1_top    = Column(Integer, default=60_000)
    paye_bracket_2_top    = Column(Integer, default=100_000)
    paye_bracket_3_top    = Column(Integer, default=200_000)
    paye_rate_1           = Column(Numeric(6, 5), default=0.10000)
    paye_rate_2           = Column(Numeric(6, 5), default=0.20000)
    paye_rate_3           = Column(Numeric(6, 5), default=0.30000)
    created_by            = Column(String(100))
    notes                 = Column(Text)
    created_at            = Column(DateTime(timezone=True), server_default=func.now())

class DeclarationTracking(Base):
    """
    Tracks the payroll declaration pipeline per employer per month.
    One row per employer per period (year + month).

    Stages (in order):
      1. payroll_confirmed   — client confirmed monthly review
      2. file_generated      — Ishema annexure file created
      3. filed               — filed on Ishema, receipt uploaded
      4. taxes_paid          — taxes confirmed paid
    """
    __tablename__ = "declaration_tracking"

    id                   = Column(Integer, primary_key=True)
    employer_id          = Column(Integer, ForeignKey("employers.id", ondelete="CASCADE"), nullable=False)
    period_year          = Column(Integer, nullable=False)
    period_month         = Column(Integer, nullable=False)   # 1-12

    # Stage flags — each one can be set independently
    payroll_confirmed    = Column(Boolean, default=False)
    payroll_confirmed_at = Column(DateTime(timezone=True), nullable=True)
    payroll_confirmed_by = Column(String(20), default="client")   # client | operator

    file_generated       = Column(Boolean, default=False)
    file_generated_at    = Column(DateTime(timezone=True), nullable=True)
    file_generated_by    = Column(String(20), default="operator")

    filed                = Column(Boolean, default=False)
    filed_at             = Column(DateTime(timezone=True), nullable=True)
    filed_by             = Column(String(20), default="operator")
    receipt_key          = Column(String(500), nullable=True)      # S3 key of uploaded receipt

    taxes_paid           = Column(Boolean, default=False)
    taxes_paid_at        = Column(DateTime(timezone=True), nullable=True)
    taxes_paid_by        = Column(String(20), default="client")    # client | operator

    notes                = Column(Text, nullable=True)
    created_at           = Column(DateTime(timezone=True), server_default=func.now())
    updated_at           = Column(DateTime(timezone=True), onupdate=func.now())

    employer             = relationship("Employer", backref="declaration_tracking")

