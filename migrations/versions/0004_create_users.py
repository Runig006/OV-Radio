"""create users

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
from argon2 import PasswordHasher


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    users = op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('password', sa.String(length=255), nullable=False),
    sa.Column('permissions', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('users_primary')),
    sa.UniqueConstraint('name', name=op.f('users_name_unique'))
    )
    op.bulk_insert(users, [{
        'name': 'admin',
        'password': PasswordHasher().hash('123456'),
        'permissions': ['library.view', 'library.manage', 'downloads.manage', 'playlists.manage', 'users.manage'],
    }])


def downgrade() -> None:
    op.drop_table('users')
