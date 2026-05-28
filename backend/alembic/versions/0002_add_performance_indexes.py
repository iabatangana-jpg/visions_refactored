"""Add missing performance indexes

Revision ID: 0002
Revises: 0001
Create Date: 2026-03-28

Indexes added for the most common queries:
  - payroll_periods: employer lookups by year/month
  - payroll_records: period lookups (joining to periods)
  - employees: status + termination date (for active employee queries)
  - audit_logs: entity lookups (admin dashboard)
  - monthly_reviews: period queries (notification system)
"""

from alembic import op

revision      = '0002'
down_revision = '0001'
branch_labels = None
depends_on    = None


def upgrade() -> None:
    # payroll_periods — most common query: get all periods for an employer
    op.create_index(
        'ix_payroll_periods_employer_id',
        'payroll_periods', ['employer_id']
    )
    # payroll_periods — looking up a specific period for declaration
    op.create_index(
        'ix_payroll_periods_status',
        'payroll_periods', ['employer_id', 'status']
    )
    # payroll_records — joining period to its records
    op.create_index(
        'ix_payroll_records_period_id',
        'payroll_records', ['period_id']
    )
    # payroll_records — looking up all records for one employee across periods
    op.create_index(
        'ix_payroll_records_employee_id',
        'payroll_records', ['employee_id']
    )
    # employees — common: get all active employees for an employer
    op.create_index(
        'ix_employees_active',
        'employees', ['employer_id', 'status', 'termination_date']
    )
    # audit_logs — admin: look up all actions on a specific entity
    op.create_index(
        'ix_audit_logs_entity',
        'audit_logs', ['entity_type', 'entity_id']
    )
    # monthly_reviews — notification system: who has responded this period
    op.create_index(
        'ix_monthly_reviews_period',
        'monthly_reviews', ['period']
    )


def downgrade() -> None:
    op.drop_index('ix_payroll_periods_employer_id',  'payroll_periods')
    op.drop_index('ix_payroll_periods_status',        'payroll_periods')
    op.drop_index('ix_payroll_records_period_id',     'payroll_records')
    op.drop_index('ix_payroll_records_employee_id',   'payroll_records')
    op.drop_index('ix_employees_active',              'employees')
    op.drop_index('ix_audit_logs_entity',             'audit_logs')
    op.drop_index('ix_monthly_reviews_period',        'monthly_reviews')
