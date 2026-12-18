"""external key formats

Revision ID: 0027
Revises: 0026
"""
import re

from alembic import op
import sqlalchemy as sa


revision = '0027'
down_revision = '0026'
branch_labels = None
depends_on = None

BATCH_SIZE = 500
TABLE_NAMES = ('song_external_ids', 'album_external_ids', 'artist_external_ids', 'genre_external_ids')
MUSICBRAINZ = 'musicbrainz.org'
SPOTIFY = 'spotify.com'
WIKIPEDIA = 'wikipedia.org'
WEBSITE = 'website'
OFFICIAL_WEBSITE = 'official_website'

# The kind written in front of the id of a provider, by table: the ids of the external keys carry it now
KIND_BY_PROVIDER = {
    'song_external_ids': {
        'musicbrainz.org': 'recording',
        'spotify.com': 'track',
    },
    'album_external_ids': {
        'musicbrainz.org': 'release-group',
        'spotify.com': 'album',
    },
    'artist_external_ids': {
        'musicbrainz.org': 'artist',
        'spotify.com': 'artist',
    },
    'genre_external_ids': {
        'musicbrainz.org': 'genre',
    },
}

# The Wikipedia URL of before, and the language and title of the id that replaces it
WIKIPEDIA_URL_PATTERN = re.compile(r'https://([a-z][a-z0-9-]*)\.wikipedia\.org/wiki/(.+)')


def build_table(table_name: str) -> sa.TableClause:
    return sa.table(
        table_name,
        sa.column('id', sa.Integer()),
        sa.column('provider', sa.String()),
        sa.column('external_id', sa.String()),
        sa.column('extras', sa.JSON()),
    )


def upgrade_external_id(table_name: str, provider: str, external_id: str) -> dict | None:
    if provider == WIKIPEDIA:
        return upgrade_wikipedia(external_id)
    kind = KIND_BY_PROVIDER[table_name].get(provider)
    if kind is None or ':' in external_id:
        return None
    return {'external_id': kind + ':' + external_id}


def upgrade_wikipedia(external_id: str) -> dict | None:
    found = WIKIPEDIA_URL_PATTERN.fullmatch(external_id)
    if found is None:
        return None
    language = found.group(1)
    title = found.group(2)
    return {'external_id': language + ':' + title, 'extras': {}}


def downgrade_external_id(table_name: str, provider: str, external_id: str) -> dict | None:
    if provider == WIKIPEDIA:
        return downgrade_wikipedia(external_id)
    if provider not in (MUSICBRAINZ, SPOTIFY) or ':' not in external_id:
        return None
    return {'external_id': external_id.split(':', 1)[1]}


def downgrade_wikipedia(external_id: str) -> dict | None:
    if external_id.startswith('https://') or ':' not in external_id:
        return None
    language, title = external_id.split(':', 1)
    url = 'https://' + language + '.wikipedia.org/wiki/' + title
    return {'external_id': url, 'extras': {'language': language}}


def rename_provider(table_name: str, old_provider: str, new_provider: str) -> None:
    connection = op.get_bind()
    table = build_table(table_name)
    connection.execute(sa.update(table).where(table.c.provider == old_provider).values(provider=new_provider))


def convert_table(table_name: str, convert) -> None:
    # The rows are read in batches ordered by id, and each changed row is updated by its id
    connection = op.get_bind()
    table = build_table(table_name)
    last_id = 0
    while True:
        rows = connection.execute(
            sa.select(table.c.id, table.c.provider, table.c.external_id)
            .where(table.c.id > last_id)
            .order_by(table.c.id)
            .limit(BATCH_SIZE)
        ).fetchall()
        if not rows:
            return
        for row in rows:
            values = convert(table_name, row.provider, row.external_id)
            if values is not None:
                connection.execute(sa.update(table).where(table.c.id == row.id).values(**values))
        last_id = rows[-1].id


def upgrade() -> None:
    for table_name in TABLE_NAMES:
        rename_provider(table_name, WEBSITE, OFFICIAL_WEBSITE)
    for table_name in TABLE_NAMES:
        convert_table(table_name, upgrade_external_id)


def downgrade() -> None:
    for table_name in TABLE_NAMES:
        convert_table(table_name, downgrade_external_id)
    for table_name in TABLE_NAMES:
        rename_provider(table_name, OFFICIAL_WEBSITE, WEBSITE)
