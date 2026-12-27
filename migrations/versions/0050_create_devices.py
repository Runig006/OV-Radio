"""create devices

Revision ID: 0050
Revises: 0049
"""
from alembic import op
import sqlalchemy as sa


revision = '0050'
down_revision = '0049'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('devices',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('module', sa.String(length=64), nullable=False),
    sa.Column('device_key', sa.String(length=255), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('radio_id', sa.Integer(), nullable=True),
    sa.Column('volume', sa.Integer(), nullable=True),
    sa.Column('output_delay_ms', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['radio_id'], ['radios.id'], name=op.f('devices_radio_id_foreign'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('devices_primary')),
    sa.UniqueConstraint('module', 'device_key', name=op.f('devices_module_device_key_unique'))
    )
    op.create_index(op.f('devices_radio_id_index'), 'devices', ['radio_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('devices_radio_id_index'), table_name='devices')
    op.drop_table('devices')
