"""add radio song playing and auto discover

Revision ID: 0046
Revises: 0044
"""
from alembic import op
import sqlalchemy as sa


revision = '0046'
down_revision = '0044'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No entry was marked: the radios start on their first entry; the default only fills the rows and goes away
    with op.batch_alter_table('radio_songs') as batch_op:
        batch_op.add_column(sa.Column('playing', sa.Boolean(), server_default=sa.false(), nullable=False))
    with op.batch_alter_table('radio_songs') as batch_op:
        batch_op.alter_column('playing', existing_type=sa.Boolean(), existing_nullable=False, server_default=None)
    # MySQL has no partial indexes: there the code alone keeps one marker per radio
    if op.get_bind().dialect.name == 'sqlite':
        op.create_index(op.f('radio_songs_playing_unique'), 'radio_songs', ['radio_id'], unique=True, sqlite_where=sa.text('playing = 1'))

    # The automatic discover of the radios, off at first; the defaults only fill the rows and go away
    with op.batch_alter_table('radios') as batch_op:
        batch_op.add_column(sa.Column('auto_discover', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('auto_discover_below', sa.Integer(), server_default='3', nullable=False))
        batch_op.add_column(sa.Column('auto_discover_count', sa.Integer(), server_default='5', nullable=False))
        batch_op.add_column(sa.Column('auto_discover_user_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(op.f('radios_auto_discover_user_id_foreign'), 'users', ['auto_discover_user_id'], ['id'], ondelete='SET NULL')
    with op.batch_alter_table('radios') as batch_op:
        batch_op.alter_column('auto_discover', existing_type=sa.Boolean(), existing_nullable=False, server_default=None)
        batch_op.alter_column('auto_discover_below', existing_type=sa.Integer(), existing_nullable=False, server_default=None)
        batch_op.alter_column('auto_discover_count', existing_type=sa.Integer(), existing_nullable=False, server_default=None)


def downgrade() -> None:
    with op.batch_alter_table('radios') as batch_op:
        batch_op.drop_constraint(op.f('radios_auto_discover_user_id_foreign'), type_='foreignkey')
        batch_op.drop_column('auto_discover_user_id')
        batch_op.drop_column('auto_discover_count')
        batch_op.drop_column('auto_discover_below')
        batch_op.drop_column('auto_discover')
    if op.get_bind().dialect.name == 'sqlite':
        op.drop_index(op.f('radio_songs_playing_unique'), table_name='radio_songs')
    with op.batch_alter_table('radio_songs') as batch_op:
        batch_op.drop_column('playing')
