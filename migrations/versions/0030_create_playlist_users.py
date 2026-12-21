"""create playlist users

Revision ID: 0030
Revises: 0029
"""
from alembic import op
import sqlalchemy as sa


revision = '0030'
down_revision = '0029'
branch_labels = None
depends_on = None

BATCH_SIZE = 500


def build_playlists_table(with_user: bool) -> sa.TableClause:
    columns = [
        sa.column('id', sa.Integer()),
        sa.column('created_at', sa.DateTime()),
        sa.column('updated_at', sa.DateTime()),
    ]
    if with_user:
        columns.append(sa.column('user_id', sa.Integer()))
    return sa.table('playlists', *columns)


def build_playlist_users_table() -> sa.TableClause:
    return sa.table(
        'playlist_users',
        sa.column('id', sa.Integer()),
        sa.column('playlist_id', sa.Integer()),
        sa.column('user_id', sa.Integer()),
        sa.column('can_edit', sa.Boolean()),
        sa.column('created_at', sa.DateTime()),
        sa.column('updated_at', sa.DateTime()),
    )


def copy_owners() -> None:
    # The owner of each playlist is its first editor
    playlists = build_playlists_table(True)
    playlist_users = build_playlist_users_table()
    statement = sa.select(playlists.c.id, playlists.c.user_id, sa.true(), playlists.c.created_at, playlists.c.updated_at)
    insert = sa.insert(playlist_users).from_select(
        ['playlist_id', 'user_id', 'can_edit', 'created_at', 'updated_at'],
        statement,
    )
    op.get_bind().execute(insert)


def restore_owners() -> None:
    # Back to one owner: the first editor, or the first user when it has no editor, read in batches ordered by id
    connection = op.get_bind()
    playlists = build_playlists_table(True)
    playlist_users = build_playlist_users_table()
    last_id = 0
    while True:
        statement = sa.select(playlists.c.id)
        statement = statement.where(playlists.c.id > last_id)
        statement = statement.order_by(playlists.c.id)
        statement = statement.limit(BATCH_SIZE)
        playlist_ids = connection.execute(statement).scalars().all()
        if not playlist_ids:
            return
        for playlist_id in playlist_ids:
            statement = sa.select(playlist_users.c.user_id)
            statement = statement.where(playlist_users.c.playlist_id == playlist_id)
            statement = statement.order_by(playlist_users.c.can_edit.desc(), playlist_users.c.id)
            statement = statement.limit(1)
            user_id = connection.execute(statement).scalar()
            update = sa.update(playlists)
            update = update.where(playlists.c.id == playlist_id)
            update = update.values(user_id=user_id)
            connection.execute(update)
        last_id = playlist_ids[-1]


def upgrade() -> None:
    op.create_table('playlist_users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('playlist_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('can_edit', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['playlist_id'], ['playlists.id'], name=op.f('playlist_users_playlist_id_foreign'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('playlist_users_user_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('playlist_users_primary')),
    sa.UniqueConstraint('playlist_id', 'user_id', name=op.f('playlist_users_playlist_id_user_id_unique'))
    )
    op.create_index(op.f('playlist_users_user_id_index'), 'playlist_users', ['user_id'], unique=False)
    copy_owners()
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.drop_constraint(op.f('playlists_user_id_foreign'), type_='foreignkey')
        batch_op.drop_index(op.f('playlists_user_id_index'))
        batch_op.drop_column('user_id')


def downgrade() -> None:
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
    restore_owners()
    with op.batch_alter_table('playlists') as batch_op:
        batch_op.alter_column('user_id', existing_type=sa.Integer(), nullable=False)
        batch_op.create_index(op.f('playlists_user_id_index'), ['user_id'], unique=False)
        batch_op.create_foreign_key(op.f('playlists_user_id_foreign'), 'users', ['user_id'], ['id'], ondelete='RESTRICT')
    op.drop_index(op.f('playlist_users_user_id_index'), table_name='playlist_users')
    op.drop_table('playlist_users')
