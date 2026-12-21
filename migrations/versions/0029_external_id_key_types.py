"""external id key types

Revision ID: 0029
Revises: 0028
"""
from alembic import op
import sqlalchemy as sa


revision = '0029'
down_revision = '0028'
branch_labels = None
depends_on = None

BATCH_SIZE = 500
TABLE_NAMES = ('song_external_ids', 'album_external_ids', 'artist_external_ids', 'genre_external_ids')
OWNER_COLUMNS = {
    'song_external_ids': 'song_id',
    'album_external_ids': 'album_id',
    'artist_external_ids': 'artist_id',
    'genre_external_ids': 'genre_id',
}
# The providers whose ids were written as "<kind>:<id>"
KIND_PROVIDERS = ('musicbrainz.org', 'spotify.com')
PLAIN_KEY_TYPE = 'id'


def build_table(table_name: str) -> sa.TableClause:
    return sa.table(
        table_name,
        sa.column('id', sa.Integer()),
        sa.column('provider', sa.String()),
        sa.column('key_type', sa.String()),
        sa.column('external_id', sa.String()),
    )


def build_old_unique_name(table_name: str) -> str:
    # The song ids are unique by themselves, the others by owner
    if table_name == 'song_external_ids':
        return 'song_external_ids_provider_external_id_unique'
    return f'{table_name}_{OWNER_COLUMNS[table_name]}_provider_external_id_unique'


def build_new_unique_name(table_name: str) -> str:
    if table_name == 'song_external_ids':
        return 'song_external_ids_provider_key_type_external_id_unique'
    return f'{table_name}_{OWNER_COLUMNS[table_name]}_provider_key_type_external_id_unique'


def build_index_name(table_name: str) -> str:
    return f'{table_name}_provider_key_type_external_id_index'


def build_old_unique_columns(table_name: str) -> list[str]:
    if table_name == 'song_external_ids':
        return ['provider', 'external_id']
    return [OWNER_COLUMNS[table_name], 'provider', 'external_id']


def build_new_unique_columns(table_name: str) -> list[str]:
    if table_name == 'song_external_ids':
        return ['provider', 'key_type', 'external_id']
    return [OWNER_COLUMNS[table_name], 'provider', 'key_type', 'external_id']


def split_key_type(provider: str, external_id: str) -> dict:
    # "<kind>:<id>" becomes the key type <kind> and the bare id; every other id is kept with the key type id
    if provider in KIND_PROVIDERS:
        kind, _, plain_id = external_id.partition(':')
        return {'key_type': kind, 'external_id': plain_id}
    return {'key_type': PLAIN_KEY_TYPE, 'external_id': external_id}


def join_key_type(provider: str, key_type: str, external_id: str) -> str:
    if provider in KIND_PROVIDERS:
        return key_type + ':' + external_id
    return external_id


def convert_table(table_name: str, is_upgrade: bool) -> None:
    # The rows are read in batches ordered by id, and each row is updated by its id
    connection = op.get_bind()
    table = build_table(table_name)
    last_id = 0
    while True:
        rows = connection.execute(
            sa.select(table.c.id, table.c.provider, table.c.key_type, table.c.external_id)
            .where(table.c.id > last_id)
            .order_by(table.c.id)
            .limit(BATCH_SIZE)
        ).fetchall()
        if not rows:
            return
        for row in rows:
            if is_upgrade:
                values = split_key_type(row.provider, row.external_id)
            else:
                values = {'external_id': join_key_type(row.provider, row.key_type, row.external_id)}
            connection.execute(sa.update(table).where(table.c.id == row.id).values(**values))
        last_id = rows[-1].id


def upgrade() -> None:
    for table_name in TABLE_NAMES:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.add_column(sa.Column('key_type', sa.String(length=50), nullable=True))

    for table_name in TABLE_NAMES:
        convert_table(table_name, True)

    for table_name in TABLE_NAMES:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column('key_type', existing_type=sa.String(length=50), nullable=False)
            batch_op.drop_column('extras')
            # The new unique first: in MariaDB the foreign key of the owner uses the old one as its index, and an index
            # a foreign key needs cannot be dropped while it has no other
            batch_op.create_unique_constraint(
                op.f(build_new_unique_name(table_name)),
                build_new_unique_columns(table_name),
            )
            batch_op.drop_constraint(op.f(build_old_unique_name(table_name)), type_='unique')
        if table_name != 'song_external_ids':
            op.create_index(
                op.f(build_index_name(table_name)),
                table_name,
                ['provider', 'key_type', 'external_id'],
                unique=False,
            )


def downgrade() -> None:
    for table_name in TABLE_NAMES:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.add_column(sa.Column('extras', sa.JSON(), nullable=False, server_default='{}'))

    for table_name in TABLE_NAMES:
        convert_table(table_name, False)

    for table_name in TABLE_NAMES:
        if table_name != 'song_external_ids':
            op.drop_index(op.f(build_index_name(table_name)), table_name=table_name)
        with op.batch_alter_table(table_name) as batch_op:
            # The old unique first, for the same foreign key as in the upgrade
            batch_op.create_unique_constraint(
                op.f(build_old_unique_name(table_name)),
                build_old_unique_columns(table_name),
            )
            batch_op.drop_constraint(op.f(build_new_unique_name(table_name)), type_='unique')
            batch_op.drop_column('key_type')
            batch_op.alter_column('extras', existing_type=sa.JSON(), existing_nullable=False, server_default=None)
