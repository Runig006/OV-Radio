"""create playlists

Revision ID: 0009
Revises: 0008
"""
from alembic import op
import sqlalchemy as sa


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('playlists',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('public', sa.Boolean(), nullable=False),
    sa.Column('sources', sa.JSON(), nullable=True),
    sa.Column('expires_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('playlists_user_id_foreign'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('playlists_primary'))
    )
    op.create_index(op.f('playlists_user_id_index'), 'playlists', ['user_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('playlists_user_id_index'), table_name='playlists')
    op.drop_table('playlists')
