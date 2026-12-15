"""initial

Revision ID: 0001
Revises: 
Create Date: 2026-12-15 18:34:09.981803
"""
from alembic import op
import sqlalchemy as sa


revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('artists',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('name_searchable', sa.String(length=255), nullable=False),
    sa.Column('image', sa.String(length=1024), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('artists_primary'))
    )
    op.create_index(op.f('artists_name_searchable_index'), 'artists', ['name_searchable'], unique=False)
    op.create_table('genres',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('name_searchable', sa.String(length=100), nullable=False),
    sa.Column('aliases', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('genres_primary')),
    sa.UniqueConstraint('name', name=op.f('genres_name_unique'))
    )
    op.create_index(op.f('genres_name_searchable_index'), 'genres', ['name_searchable'], unique=False)
    op.create_table('settings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(length=255), nullable=False),
    sa.Column('value', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('settings_primary')),
    sa.UniqueConstraint('key', name=op.f('settings_key_unique'))
    )
    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('password', sa.String(length=255), nullable=False),
    sa.Column('permissions', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('users_primary')),
    sa.UniqueConstraint('name', name=op.f('users_name_unique'))
    )
    op.create_table('albums',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('name_searchable', sa.String(length=255), nullable=False),
    sa.Column('artist_id', sa.Integer(), nullable=False),
    sa.Column('year', sa.Integer(), nullable=True),
    sa.Column('cover', sa.String(length=1024), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['artist_id'], ['artists.id'], name=op.f('albums_artist_id_foreign'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('albums_primary'))
    )
    op.create_index(op.f('albums_artist_id_index'), 'albums', ['artist_id'], unique=False)
    op.create_index(op.f('albums_name_searchable_index'), 'albums', ['name_searchable'], unique=False)
    op.create_table('api_keys',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('key_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('api_keys_user_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('api_keys_primary')),
    sa.UniqueConstraint('key_hash', name=op.f('api_keys_key_hash_unique'))
    )
    op.create_index(op.f('api_keys_user_id_index'), 'api_keys', ['user_id'], unique=False)
    op.create_table('artist_external_ids',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('artist_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('external_id', sa.String(length=512), nullable=False),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('extras', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['artist_id'], ['artists.id'], name=op.f('artist_external_ids_artist_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('artist_external_ids_primary')),
    sa.UniqueConstraint('artist_id', 'provider', 'external_id', name=op.f('artist_external_ids_artist_id_provider_external_id_unique'))
    )
    op.create_table('genre_external_ids',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('genre_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('external_id', sa.String(length=512), nullable=False),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('extras', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['genre_id'], ['genres.id'], name=op.f('genre_external_ids_genre_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('genre_external_ids_primary')),
    sa.UniqueConstraint('genre_id', 'provider', 'external_id', name=op.f('genre_external_ids_genre_id_provider_external_id_unique'))
    )
    op.create_table('playlists',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('public', sa.Boolean(), nullable=False),
    sa.Column('sources', sa.JSON(), nullable=True),
    sa.Column('synced_at', sa.DateTime(), nullable=True),
    sa.Column('sync_interval_hours', sa.SmallInteger(), nullable=True),
    sa.Column('expires_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('playlists_user_id_foreign'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('playlists_primary'))
    )
    op.create_index(op.f('playlists_user_id_index'), 'playlists', ['user_id'], unique=False)
    op.create_table('album_external_ids',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('album_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('external_id', sa.String(length=512), nullable=False),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('extras', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['album_id'], ['albums.id'], name=op.f('album_external_ids_album_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('album_external_ids_primary')),
    sa.UniqueConstraint('album_id', 'provider', 'external_id', name=op.f('album_external_ids_album_id_provider_external_id_unique'))
    )
    op.create_table('songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('title_searchable', sa.String(length=255), nullable=False),
    sa.Column('file', sa.String(length=1024), nullable=True),
    sa.Column('md5', sa.CHAR(length=32), nullable=True),
    sa.Column('cover', sa.String(length=1024), nullable=True),
    sa.Column('file_status', sa.SmallInteger(), nullable=False),
    sa.Column('info_status', sa.SmallInteger(), nullable=False),
    sa.Column('info_hint', sa.String(length=255), nullable=True),
    sa.Column('info_retry_at', sa.DateTime(), nullable=True),
    sa.Column('origin', sa.SmallInteger(), nullable=False),
    sa.Column('variant', sa.String(length=20), nullable=True),
    sa.Column('duration', sa.Integer(), nullable=True),
    sa.Column('size', sa.BigInteger(), nullable=True),
    sa.Column('bit_rate', sa.Integer(), nullable=True),
    sa.Column('sampling_rate', sa.Integer(), nullable=True),
    sa.Column('channel_count', sa.Integer(), nullable=True),
    sa.Column('replaygain_track_gain', sa.Numeric(precision=6, scale=2), nullable=True),
    sa.Column('replaygain_track_peak', sa.Numeric(precision=9, scale=6), nullable=True),
    sa.Column('expires_at', sa.DateTime(), nullable=True),
    sa.Column('manual_edited_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('songs_primary'))
    )
    op.create_index(op.f('songs_title_searchable_index'), 'songs', ['title_searchable'], unique=False)
    op.create_table('artist_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('artist_id', sa.Integer(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('is_primary', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['artist_id'], ['artists.id'], name=op.f('artist_songs_artist_id_foreign'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('artist_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('artist_songs_primary')),
    sa.UniqueConstraint('song_id', 'artist_id', name=op.f('artist_songs_song_id_artist_id_unique'))
    )
    op.create_index(op.f('artist_songs_artist_id_index'), 'artist_songs', ['artist_id'], unique=False)
    op.create_index(op.f('artist_songs_song_id_is_primary_index'), 'artist_songs', ['song_id', 'is_primary'], unique=False)
    op.create_table('genre_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('genre_id', sa.Integer(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['genre_id'], ['genres.id'], name=op.f('genre_songs_genre_id_foreign'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('genre_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('genre_songs_primary')),
    sa.UniqueConstraint('song_id', 'genre_id', name=op.f('genre_songs_song_id_genre_id_unique'))
    )
    op.create_index(op.f('genre_songs_genre_id_index'), 'genre_songs', ['genre_id'], unique=False)
    op.create_table('album_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('album_id', sa.Integer(), nullable=False),
    sa.Column('disc', sa.Integer(), nullable=True),
    sa.Column('track', sa.Integer(), nullable=True),
    sa.Column('is_primary', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('album_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['album_id'], ['albums.id'], name=op.f('album_songs_album_id_foreign'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('album_songs_primary')),
    sa.UniqueConstraint('song_id', 'album_id', name=op.f('album_songs_song_id_album_id_unique'))
    )
    op.create_index(op.f('album_songs_album_id_disc_track_index'), 'album_songs', ['album_id', 'disc', 'track'], unique=False)
    op.create_index(op.f('album_songs_song_id_is_primary_index'), 'album_songs', ['song_id', 'is_primary'], unique=False)
    op.create_table('playlist_songs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('playlist_id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('sort', sa.Integer(), nullable=False),
    sa.Column('source_id', sa.String(length=36), nullable=True),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['playlist_id'], ['playlists.id'], name=op.f('playlist_songs_playlist_id_foreign'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('playlist_songs_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('playlist_songs_primary'))
    )
    op.create_index(op.f('playlist_songs_playlist_id_sort_index'), 'playlist_songs', ['playlist_id', 'sort'], unique=False)
    op.create_index(op.f('playlist_songs_song_id_index'), 'playlist_songs', ['song_id'], unique=False)
    op.create_table('song_external_ids',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('song_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('external_id', sa.String(length=512), nullable=False),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('extras', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
    sa.ForeignKeyConstraint(['song_id'], ['songs.id'], name=op.f('song_external_ids_song_id_foreign'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('song_external_ids_primary')),
    sa.UniqueConstraint('provider', 'external_id', name=op.f('song_external_ids_provider_external_id_unique'))
    )
    op.create_index(op.f('song_external_ids_song_id_index'), 'song_external_ids', ['song_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('song_external_ids_song_id_index'), table_name='song_external_ids')
    op.drop_table('song_external_ids')
    op.drop_index(op.f('playlist_songs_song_id_index'), table_name='playlist_songs')
    op.drop_index(op.f('playlist_songs_playlist_id_sort_index'), table_name='playlist_songs')
    op.drop_table('playlist_songs')
    op.drop_index(op.f('album_songs_song_id_is_primary_index'), table_name='album_songs')
    op.drop_index(op.f('album_songs_album_id_disc_track_index'), table_name='album_songs')
    op.drop_table('album_songs')
    op.drop_index(op.f('genre_songs_genre_id_index'), table_name='genre_songs')
    op.drop_table('genre_songs')
    op.drop_index(op.f('artist_songs_song_id_is_primary_index'), table_name='artist_songs')
    op.drop_index(op.f('artist_songs_artist_id_index'), table_name='artist_songs')
    op.drop_table('artist_songs')
    op.drop_index(op.f('songs_title_searchable_index'), table_name='songs')
    op.drop_table('songs')
    op.drop_table('album_external_ids')
    op.drop_index(op.f('playlists_user_id_index'), table_name='playlists')
    op.drop_table('playlists')
    op.drop_table('genre_external_ids')
    op.drop_table('artist_external_ids')
    op.drop_index(op.f('api_keys_user_id_index'), table_name='api_keys')
    op.drop_table('api_keys')
    op.drop_index(op.f('albums_name_searchable_index'), table_name='albums')
    op.drop_index(op.f('albums_artist_id_index'), table_name='albums')
    op.drop_table('albums')
    op.drop_table('users')
    op.drop_table('settings')
    op.drop_index(op.f('genres_name_searchable_index'), table_name='genres')
    op.drop_table('genres')
    op.drop_index(op.f('artists_name_searchable_index'), table_name='artists')
    op.drop_table('artists')
