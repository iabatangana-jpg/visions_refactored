"""Create all tables — initial migration

Revision ID: 0001
Revises: 
Create Date: 2026-03-28
"""

from alembic import op
import sqlalchemy as sa

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create all tables from scratch."""

    op.create_table('employers',
        sa.Column('id',                      sa.Integer(),     nullable=False),
        sa.Column('email',                   sa.String(255),   nullable=False),
        sa.Column('password_hash',           sa.String(255),   nullable=False),
        sa.Column('full_name',               sa.String(100),   nullable=False),
        sa.Column('phone_number',            sa.String(30),    nullable=True),
        sa.Column('role',                    sa.String(20),    nullable=False, server_default='employer'),
        sa.Column('declaration_type',        sa.String(30),    nullable=True),
        sa.Column('income_source',           sa.String(20),    nullable=True),
        sa.Column('declaration_scope',       sa.String(20),    nullable=True),
        sa.Column('has_tin',                 sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('tin_type',                sa.String(20),    nullable=True),
        sa.Column('tin_number_encrypted',    sa.String(500),   nullable=True),
        sa.Column('has_worked_in_rwanda',    sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('has_been_on_payroll',     sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('rssb_number_encrypted',   sa.String(500),   nullable=True),
        sa.Column('ishema_history',          sa.String(20),    nullable=True),
        sa.Column('ishema_phone',            sa.String(30),    nullable=True),
        sa.Column('id_document_type',        sa.String(20),    nullable=True),
        sa.Column('id_document_key',         sa.String(500),   nullable=True),
        sa.Column('personal_income_currency',sa.String(10),    nullable=True),
        sa.Column('personal_income_net',     sa.Numeric(15,2), nullable=True),
        sa.Column('ishema_permission',       sa.String(20),    nullable=True, server_default='operator_only'),
        sa.Column('is_active',               sa.Boolean(),     nullable=True, server_default='true'),
        sa.Column('email_verified',          sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('onboarding_status',       sa.String(20),    nullable=True, server_default='incomplete'),
        sa.Column('onboarding_step',         sa.Integer(),     nullable=True, server_default='1'),
        sa.Column('created_at',              sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at',              sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_login_at',           sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_employers_email', 'employers', ['email'], unique=True)

    op.create_table('employees',
        sa.Column('id',                      sa.Integer(),     nullable=False),
        sa.Column('employer_id',             sa.Integer(),     nullable=False),
        sa.Column('family_name',             sa.String(100),   nullable=False),
        sa.Column('other_name',              sa.String(100),   nullable=False),
        sa.Column('nid_encrypted',           sa.String(500),   nullable=False),
        sa.Column('doc_type',                sa.String(20),    nullable=True, server_default='national_id'),
        sa.Column('nid_document_key',        sa.String(500),   nullable=True),
        sa.Column('has_rssb',                sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('rssb_number_encrypted',   sa.String(500),   nullable=True),
        sa.Column('input_type',              sa.String(10),    nullable=True, server_default='net'),
        sa.Column('net_salary',              sa.Numeric(15,2), nullable=True),
        sa.Column('gross_salary',            sa.Numeric(15,2), nullable=True),
        sa.Column('transport_cash',          sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('other_benefits',          sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('start_date',              sa.Date(),        nullable=False),
        sa.Column('termination_date',        sa.Date(),        nullable=True),
        sa.Column('terminal_benefits',       sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('termination_reason',      sa.String(30),    nullable=True),
        sa.Column('status',                  sa.String(20),    nullable=True, server_default='active'),
        sa.Column('notes',                   sa.Text(),        nullable=True),
        sa.Column('created_at',              sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at',              sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['employer_id'], ['employers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_employees_employer_status', 'employees', ['employer_id', 'status'])

    op.create_table('payroll_periods',
        sa.Column('id',                  sa.Integer(),     nullable=False),
        sa.Column('employer_id',         sa.Integer(),     nullable=False),
        sa.Column('period_year',         sa.Integer(),     nullable=False),
        sa.Column('period_month',        sa.Integer(),     nullable=False),
        sa.Column('status',              sa.String(20),    nullable=True, server_default='draft'),
        sa.Column('total_net_paid',      sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('total_transport',     sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('total_benefits',      sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('total_paye',          sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('total_pension',       sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('total_maternity',     sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('total_cbhi',          sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('total_to_declare',    sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('total_employer_cost', sa.Numeric(15,2), nullable=True, server_default='0'),
        sa.Column('employee_count',      sa.Integer(),     nullable=True, server_default='0'),
        sa.Column('declaration_scope',   sa.String(20),    nullable=True),
        sa.Column('declared_at',         sa.DateTime(timezone=True), nullable=True),
        sa.Column('ishema_file_key',     sa.String(500),   nullable=True),
        sa.Column('created_at',          sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at',          sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['employer_id'], ['employers.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_payroll_periods_employer_period', 'payroll_periods',
                    ['employer_id', 'period_year', 'period_month'], unique=True)

    op.create_table('payroll_records',
        sa.Column('id',                  sa.Integer(),     nullable=False),
        sa.Column('period_id',           sa.Integer(),     nullable=False),
        sa.Column('employee_id',         sa.Integer(),     nullable=False),
        sa.Column('input_type',          sa.String(10),    nullable=True),
        sa.Column('salary_input',        sa.Numeric(15,2), nullable=True),
        sa.Column('transport_cash',      sa.Numeric(15,2), nullable=True),
        sa.Column('other_benefits',      sa.Numeric(15,2), nullable=True),
        sa.Column('terminal_benefits',   sa.Numeric(15,2), nullable=True),
        sa.Column('gross_salary',        sa.Numeric(15,2), nullable=True),
        sa.Column('total_gross',         sa.Numeric(15,2), nullable=True),
        sa.Column('pension_employee',    sa.Numeric(15,2), nullable=True),
        sa.Column('maternity_employee',  sa.Numeric(15,2), nullable=True),
        sa.Column('paye',                sa.Numeric(15,2), nullable=True),
        sa.Column('cbhi',                sa.Numeric(15,2), nullable=True),
        sa.Column('net_paid',            sa.Numeric(15,2), nullable=True),
        sa.Column('pension_employer',    sa.Numeric(15,2), nullable=True),
        sa.Column('maternity_employer',  sa.Numeric(15,2), nullable=True),
        sa.Column('total_to_declare',    sa.Numeric(15,2), nullable=True),
        sa.Column('total_employer_cost', sa.Numeric(15,2), nullable=True),
        sa.Column('created_at',          sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.ForeignKeyConstraint(['employee_id'], ['employees.id']),
        sa.ForeignKeyConstraint(['period_id'], ['payroll_periods.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )

    op.create_table('notifications',
        sa.Column('id',          sa.Integer(),  nullable=False),
        sa.Column('employer_id', sa.Integer(),  nullable=False),
        sa.Column('type',        sa.String(30), nullable=False),
        sa.Column('title',       sa.String(200),nullable=False),
        sa.Column('message',     sa.Text(),     nullable=False),
        sa.Column('is_read',     sa.Boolean(),  nullable=True, server_default='false'),
        sa.Column('created_at',  sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.ForeignKeyConstraint(['employer_id'], ['employers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_notifications_employer_read', 'notifications', ['employer_id', 'is_read'])

    op.create_table('monthly_reviews',
        sa.Column('id',          sa.Integer(),  nullable=False),
        sa.Column('employer_id', sa.Integer(),  nullable=False),
        sa.Column('period',      sa.String(7),  nullable=False),
        sa.Column('response',    sa.String(20), nullable=False),
        sa.Column('responded_at',sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.ForeignKeyConstraint(['employer_id'], ['employers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_monthly_reviews_employer_period', 'monthly_reviews',
                    ['employer_id', 'period'], unique=True)

    op.create_table('audit_logs',
        sa.Column('id',           sa.Integer(),   nullable=False),
        sa.Column('employer_id',  sa.Integer(),   nullable=True),
        sa.Column('action',       sa.String(100), nullable=False),
        sa.Column('entity_type',  sa.String(50),  nullable=True),
        sa.Column('entity_id',    sa.Integer(),   nullable=True),
        sa.Column('detail',       sa.Text(),      nullable=True),
        sa.Column('ip_address',   sa.String(45),  nullable=True),
        sa.Column('performed_at', sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.ForeignKeyConstraint(['employer_id'], ['employers.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_audit_logs_employer_action', 'audit_logs', ['employer_id', 'action'])
    op.create_index('ix_audit_logs_performed_at',    'audit_logs', ['performed_at'])

    op.create_table('tax_configurations',
        sa.Column('id',                     sa.Integer(),      nullable=False),
        sa.Column('effective_from',         sa.Date(),         nullable=False),
        sa.Column('effective_to',           sa.Date(),         nullable=True),
        sa.Column('pension_employee_rate',  sa.Numeric(6,5),   nullable=True),
        sa.Column('pension_employer_rate',  sa.Numeric(6,5),   nullable=True),
        sa.Column('maternity_rate',         sa.Numeric(6,5),   nullable=True),
        sa.Column('cbhi_rate',              sa.Numeric(6,5),   nullable=True),
        sa.Column('paye_bracket_1_top',     sa.Integer(),      nullable=True),
        sa.Column('paye_bracket_2_top',     sa.Integer(),      nullable=True),
        sa.Column('paye_bracket_3_top',     sa.Integer(),      nullable=True),
        sa.Column('paye_rate_1',            sa.Numeric(6,5),   nullable=True),
        sa.Column('paye_rate_2',            sa.Numeric(6,5),   nullable=True),
        sa.Column('paye_rate_3',            sa.Numeric(6,5),   nullable=True),
        sa.Column('notes',                  sa.Text(),         nullable=True),
        sa.Column('created_at',             sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.PrimaryKeyConstraint('id'),
    )

    # Seed initial RRA tax rates (2025)
    op.execute("""
        INSERT INTO tax_configurations
            (effective_from, pension_employee_rate, pension_employer_rate,
             maternity_rate, cbhi_rate,
             paye_bracket_1_top, paye_bracket_2_top, paye_bracket_3_top,
             paye_rate_1, paye_rate_2, paye_rate_3, notes)
        VALUES
            ('2025-01-01', 0.06000, 0.08000, 0.00300, 0.00500,
             60000, 100000, 200000,
             0.10000, 0.20000, 0.30000,
             'Initial RRA rates as of 2025')
    """)


def downgrade() -> None:
    """Drop all tables — only use this on a dev/test database."""
    op.drop_table('tax_configurations')
    op.drop_table('audit_logs')
    op.drop_table('monthly_reviews')
    op.drop_table('notifications')
    op.drop_table('payroll_records')
    op.drop_table('payroll_periods')
    op.drop_table('employees')
    op.drop_table('employers')
