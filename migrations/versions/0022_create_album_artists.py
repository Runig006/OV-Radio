"""create album_artists

Revision ID: 0022
Revises: 0021
"""
from alembic import op
import sqlalchemy as sa


revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('album_artists',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('album_id', sa.Integer(), nullable=False),
    sa.Column('artist_id', sa.Integer(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['album_id'], ['albums.id'], name=op.f('album_artists_album_id_foreign'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['artist_id'], ['artists.id'], name=op.f('album_artists_artist_id_foreign'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('album_artists_primary')),
    sa.UniqueConstraint('album_id', 'artist_id', name=op.f('album_artists_album_id_artist_id_unique'))
    )
    op.create_index(op.f('album_artists_artist_id_index'), 'album_artists', ['artist_id'], unique=False)

    # The artist of each album becomes its first and only artist
    albums = sa.table('albums', sa.column('id', sa.Integer()), sa.column('artist_id', sa.Integer()), sa.column('created_at', sa.DateTime()), sa.column('updated_at', sa.DateTime()))
    album_artists = sa.table('album_artists', sa.column('album_id', sa.Integer()), sa.column('artist_id', sa.Integer()), sa.column('sort', sa.Integer()), sa.column('created_at', sa.DateTime()), sa.column('updated_at', sa.DateTime()))
    copy = sa.select(albums.c.id, albums.c.artist_id, sa.literal(0), albums.c.created_at, albums.c.updated_at)
    connection = op.get_bind()
    connection.execute(sa.insert(album_artists).from_select(['album_id', 'artist_id', 'sort', 'created_at', 'updated_at'], copy))

    with op.batch_alter_table('albums') as batch_op:
        batch_op.drop_constraint(op.f('albums_artist_id_foreign'), type_='foreignkey')
        batch_op.drop_index(op.f('albums_artist_id_index'))
        batch_op.drop_column('artist_id')


def downgrade() -> None:
    # Albums without artists (various artists) have no artist to give back: their artist_id stays empty
    with op.batch_alter_table('albums') as batch_op:
        batch_op.add_column(sa.Column('artist_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key(op.f('albums_artist_id_foreign'), 'artists', ['artist_id'], ['id'], ondelete='RESTRICT')
        batch_op.create_index(op.f('albums_artist_id_index'), ['artist_id'], unique=False)

    albums = sa.table('albums', sa.column('id', sa.Integer()), sa.column('artist_id', sa.Integer()))
    album_artists = sa.table('album_artists', sa.column('id', sa.Integer()), sa.column('album_id', sa.Integer()), sa.column('artist_id', sa.Integer()), sa.column('sort', sa.Integer()))
    first_artist_id = sa.select(album_artists.c.artist_id).where(album_artists.c.album_id == albums.c.id).order_by(album_artists.c.sort, album_artists.c.id).limit(1).scalar_subquery()
    connection = op.get_bind()
    connection.execute(sa.update(albums).values(artist_id=first_artist_id))

    op.drop_index(op.f('album_artists_artist_id_index'), table_name='album_artists')
    op.drop_table('album_artists')
