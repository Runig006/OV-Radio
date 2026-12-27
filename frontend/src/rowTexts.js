import { getSongCover, useAlbumsStore, useArtistsStore } from './stores/library.js';

//How a song, artist, album or genre is shown in a short line: its name, its picture and what tells two of one name
//apart

//The page of each kind of group
export const GROUP_ROUTE_NAMES = {
    artists: 'library-artist',
    albums: 'library-album',
    genres: 'library-genre'
};

export function nameOfRow(kind, row) {
    return kind === 'songs' ? row.title : row.name;
}

//null when it has none; genres never have one
export function pictureOfRow(kind, row) {
    if (kind === 'songs') {
        return getSongCover(row);
    }
    return row.image ?? null;
}

//The names of the artists in the store, or Various artists when none is known; t is the one of the component
export function artistNamesOf(artistIds, t) {
    const artistsStore = useArtistsStore();
    const names = [];
    for (const artistId of artistIds) {
        const artistRow = artistsStore.byId[artistId];
        if (artistRow !== undefined) {
            names.push(artistRow.name);
        }
    }
    return names.length > 0 ? names.join(', ') : t('groups.variousArtists');
}

//Its artists, its album or its year, and its songs; t is the one of the component
export function subtitleOfRow(kind, row, t) {
    const albumsStore = useAlbumsStore();
    const parts = [];
    if (kind === 'albums' || kind === 'songs') {
        parts.push(artistNamesOf(row.artist_ids, t));
    }
    if (kind === 'songs' && row.album_id !== null) {
        const albumRow = albumsStore.byId[row.album_id];
        if (albumRow !== undefined) {
            parts.push(albumRow.name);
        }
    }
    if (kind === 'albums' && row.year !== null) {
        parts.push(String(row.year));
    }
    if (kind !== 'songs') {
        const count = row.song_count ?? 0;
        parts.push(t('groups.songs', { count: count }, count));
    }
    return parts.join(' · ');
}
