"""Add declaration tracking table

Revision ID: 0003
Revises: 0002
Create Date: 2026-04-08

Tracks the four-stage payroll declaration pipeline per employer per month:
  1. payroll_confirmed  — client confirmed monthly review
  2. file_generated     — Ishema annexure file created
  3. filed              — filed on Ishema, receipt uploaded
  4. taxes_paid         — taxes confirmed paid
"""

from alembic import op
import sqlalchemy as sa

revision      = '0003'
down_revision = '0002'
branch_labels = None
depends_on    = None


def upgrade() -> None:
    op.create_table('declaration_tracking',
        sa.Column('id',                    sa.Integer(),     nullable=False),
        sa.Column('employer_id',           sa.Integer(),     nullable=False),
        sa.Column('period_year',           sa.Integer(),     nullable=False),
        sa.Column('period_month',          sa.Integer(),     nullable=False),
        sa.Column('payroll_confirmed',     sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('payroll_confirmed_at',  sa.DateTime(timezone=True), nullable=True),
        sa.Column('payroll_confirmed_by',  sa.String(20),    nullable=True),
        sa.Column('file_generated',        sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('file_generated_at',     sa.DateTime(timezone=True), nullable=True),
        sa.Column('file_generated_by',     sa.String(20),    nullable=True),
        sa.Column('filed',                 sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('filed_at',              sa.DateTime(timezone=True), nullable=True),
        sa.Column('filed_by',              sa.String(20),    nullable=True),
        sa.Column('receipt_key',           sa.String(500),   nullable=True),
        sa.Column('taxes_paid',            sa.Boolean(),     nullable=True, server_default='false'),
        sa.Column('taxes_paid_at',         sa.DateTime(timezone=True), nullable=True),
        sa.Column('taxes_paid_by',         sa.String(20),    nullable=True),
        sa.Column('notes',                 sa.Text(),        nullable=True),
        sa.Column('created_at',            sa.DateTime(timezone=True), server_default=sa.text('now()')),
        sa.Column('updated_at',            sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['employer_id'], ['employers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    # One row per employer per period
    op.create_index(
        'ix_declaration_tracking_employer_period',
        'declaration_tracking',
        ['employer_id', 'period_year', 'period_month'],
        unique=True,
    )
    # Fast lookup of all employers for a given period (admin dashboard view)
    op.create_index(
        'ix_declaration_tracking_period',
        'declaration_tracking',
        ['period_year', 'period_month'],
    )


def downgrade() -> None:
    op.drop_table('declaration_tracking')
