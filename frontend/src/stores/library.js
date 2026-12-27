import { defineStore } from 'pinia';
import { ref } from 'vue';
import { deleteRows, findRows, mergeRows, saveRows, scrollRows } from '../api/crud.js';
import { FILE_STATUS } from '../fileStatus.js';
import { INFO_STATUS } from '../infoStatus.js';
import { SONG_STATUS } from '../songStatus.js';
import { useListingsStore } from './listings.js';

//Ids asked for in one find
const FIND_SIZE = 100;

//The backend keeps files as '<storage>://<key>'; the file name changes with the picture, so the browser can keep it
//forever
export function coverUrl(kind, id, reference) {
    if (reference === null || reference === undefined) {
        return null;
    }
    const parts = reference.split('/');
    const fileName = parts[parts.length - 1];
    return '/api/images/' + kind + '/' + id + '/' + encodeURIComponent(fileName);
}

//The status the cards and windows draw, from the two statuses of the backend; an ALTERED file is in the catalog, as a
//PLACED one, and the card shows its tagging
function toCardStatus(row) {
    switch (row.file_status) {
        case FILE_STATUS.PENDING:
            return SONG_STATUS.PLACE_PENDING;
        case FILE_STATUS.DOWNLOADING:
            return SONG_STATUS.DOWNLOADING;
        case FILE_STATUS.FAILED:
            return SONG_STATUS.FAILED;
        case FILE_STATUS.MISSING:
            return SONG_STATUS.MISSING;
        case FILE_STATUS.REQUESTED:
            return SONG_STATUS.DOWNLOADING;
        default:
            break;
    }
    if (row.info_status === INFO_STATUS.FAILED) {
        return SONG_STATUS.TAG_FAILED;
    }
    if (row.info_status === INFO_STATUS.UNSURE) {
        return SONG_STATUS.TAG_UNSURE;
    }
    if (row.info_status === INFO_STATUS.PENDING) {
        return SONG_STATUS.TAG_PENDING;
    }
    return SONG_STATUS.READY;
}

//The primary entry of a list of credits, else the first one
function pickPrimary(entries) {
    for (const entry of entries) {
        if (entry.is_primary) {
            return entry;
        }
    }
    return entries.length > 0 ? entries[0] : null;
}

function normalizeSong(row) {
    const artistSongs = row.artist_songs ?? [];
    const albumSongs = row.album_songs ?? [];
    const genreSongs = row.genre_songs ?? [];
    const primaryAlbum = pickPrimary(albumSongs);
    const artistIds = [];
    for (const credit of artistSongs) {
        artistIds.push(credit.artist_id);
    }
    const genreIds = [];
    for (const link of genreSongs) {
        genreIds.push(link.genre_id);
    }
    return {
        ...row,
        artist_ids: artistIds,
        genre_ids: genreIds,
        album_id: primaryAlbum === null ? null : primaryAlbum.album_id,
        disc: primaryAlbum === null ? null : primaryAlbum.disc,
        track: primaryAlbum === null ? null : primaryAlbum.track,
        external_ids: row.external_ids ?? [],
        aliases: row.aliases ?? [],
        status: toCardStatus(row),
        //The cover of its own; getSongCover falls back to the one of the album
        cover: coverUrl('songs', row.id, row.cover),
        year: null,
        failure: null,
        tag_hint: null
    };
}

function normalizeArtist(row) {
    return {
        ...row,
        external_ids: row.external_ids ?? [],
        aliases: row.aliases ?? [],
        image: coverUrl('artists', row.id, row.image)
    };
}

function normalizeAlbum(row) {
    const albumArtists = row.album_artists ?? [];
    const artistIds = [];
    for (const credit of albumArtists) {
        artistIds.push(credit.artist_id);
    }
    return {
        ...row,
        artist_ids: artistIds,
        external_ids: row.external_ids ?? [],
        aliases: row.aliases ?? [],
        image: coverUrl('albums', row.id, row.cover)
    };
}

function normalizeGenre(row) {
    return { ...row, external_ids: row.external_ids ?? [], aliases: row.aliases ?? [] };
}

function normalizePlaylist(row) {
    //users: who it is shared with, {user_id, user_name, can_edit}; can_edit: whether the user logged in may change it
    const normalized = {
        ...row,
        sources: row.sources ?? [],
        users: row.playlist_users ?? [],
        can_edit: row.can_edit === true,
        song_count: row.song_count,
        image: coverUrl('playlists', row.id, row.cover)
    };
    //A row of a list has no entries; the row of one playlist has them
    if (row.playlist_songs) {
        const songIds = [];
        for (const entry of row.playlist_songs) {
            songIds.push(entry.song_id);
        }
        normalized.entries = row.playlist_songs;
        normalized.song_ids = songIds;
    }
    return normalized;
}

function keep(row) {
    return row;
}

//The rows the front has seen, by id; the lists are in stores/listings.js
//onPut(row) lets a kind hand the rows it carries inside to the store of their own kind
function createKindStore(kind, normalize, onPut) {
    return defineStore(kind, function () {
        const byId = ref({});

        function put(row) {
            const normalized = normalize(row);
            byId.value[row.id] = normalized;
            if (onPut !== undefined) {
                onPut(row);
            }
            return normalized;
        }

        //A row that came inside another one: kept only when the store has no row of it yet, so it never replaces a
        //whole one
        function putNested(row) {
            if (row !== null && row !== undefined && byId.value[row.id] === undefined) {
                byId.value[row.id] = normalize(row);
            }
        }

        function forget(id) {
            delete byId.value[id];
        }

        //The rows by id with their relations, into the store; a deleted row is forgotten and not answered
        async function fetch(wantedIds) {
            const fetched = [];
            for (let start = 0; start < wantedIds.length; start += FIND_SIZE) {
                const found = await findRows(kind, wantedIds.slice(start, start + FIND_SIZE));
                for (const row of found) {
                    //A deleted song is still answered by its id
                    if (row.deleted_at) {
                        forget(row.id);
                        continue;
                    }
                    fetched.push(put(row));
                }
            }
            return fetched;
        }

        //The items go to POST /<kind>/save and the saved rows come back with their relations; same order as the items
        async function save(items) {
            const saved = await saveRows(kind, items);
            const savedIds = [];
            for (const row of saved) {
                savedIds.push(row.id);
            }
            const fetched = await fetch(savedIds);
            const ordered = [];
            for (const id of savedIds) {
                for (const row of fetched) {
                    if (row.id === id) {
                        ordered.push(row);
                    }
                }
            }
            return ordered;
        }

        async function remove(removeIds) {
            await deleteRows(kind, removeIds);
            for (const id of removeIds) {
                forget(id);
            }
        }

        //The rows of mergedIds go into the one of intoId: the store keeps that one as the API answers it
        async function merge(intoId, mergedIds) {
            const row = await mergeRows(kind, intoId, mergedIds);
            for (const id of mergedIds) {
                forget(id);
            }
            return put(row);
        }

        //The rows whose name matches the text, in name order: the suggestions of the selects
        async function search(text, limit) {
            const page = await scrollRows(kind, { search: text, sort: 'name', limit: limit });
            const found = [];
            for (const row of page.items) {
                found.push(put(row));
            }
            return found;
        }

        function reset() {
            byId.value = {};
        }

        return {
            byId,
            put,
            putNested,
            forget,
            fetch,
            save,
            remove,
            merge,
            search,
            reset
        };
    });
}

export const useArtistsStore = createKindStore('artists', normalizeArtist);

export const useGenresStore = createKindStore('genres', normalizeGenre);

//An album comes with its artists, in their order
export const useAlbumsStore = createKindStore('albums', normalizeAlbum, function (row) {
    const artists = useArtistsStore();
    for (const credit of row.album_artists ?? []) {
        artists.putNested(credit.artist);
    }
});

//A song comes with the artists, albums and genres it is credited to
export const useSongsStore = createKindStore('songs', normalizeSong, function (row) {
    const artists = useArtistsStore();
    const albums = useAlbumsStore();
    const genres = useGenresStore();
    for (const credit of row.artist_songs ?? []) {
        artists.putNested(credit.artist);
    }
    for (const entry of row.album_songs ?? []) {
        //An album nested here without its artists would be taken for a various artists one: it is left to be asked for
        if (entry.album !== null && entry.album !== undefined && entry.album.album_artists !== undefined) {
            albums.putNested(entry.album);
        }
    }
    for (const link of row.genre_songs ?? []) {
        genres.putNested(link.genre);
    }
});

//The cover of the primary album of the song, the one it shows while it has none of its own; null for a single or
//while the store does not have the album
export function getAlbumCover(song) {
    if (song.album_id === null) {
        return null;
    }
    const album = useAlbumsStore().byId[song.album_id];
    return album === undefined ? null : album.image;
}

//The cover the song shows: its own, else the one of its album, as Song.get_cover_ref does in the backend
export function getSongCover(song) {
    return song.cover ?? getAlbumCover(song);
}

export const usePlaylistsStore = createKindStore('playlists', normalizePlaylist);

//A radio as the API sends it, with its song_count and the is_discovering, discover_ghosts (the songs its discover looks
//for, {title, artists, album, duration}) and is_loading_source of its works; users: who it is shared with, {user_id,
//user_name, can_edit}, and can_edit: whether the user logged in may change it. Its automatic discover: auto_discover
//(on or off), auto_discover_below, auto_discover_count, and auto_discover_user_id and auto_discover_user_name, the user
//whose accounts it uses (null: the ones of the server)
function normalizeRadio(row) {
    return {
        ...row,
        users: row.radio_users ?? [],
        can_edit: row.can_edit === true
    };
}

export const useRadiosStore = createKindStore('radios', normalizeRadio);

export const useUsersStore = createKindStore('users', keep);

export const useApiKeysStore = createKindStore('api-keys', keep);

//The speakers of the modules that play: the lists of the settings of a module
export const useDevicesStore = createKindStore('devices', keep);

//The store of each kind of row the lists show
export function useEntityStore(kind) {
    const stores = {
        songs: useSongsStore,
        artists: useArtistsStore,
        albums: useAlbumsStore,
        genres: useGenresStore,
        playlists: usePlaylistsStore,
        radios: useRadiosStore,
        users: useUsersStore,
        'api-keys': useApiKeysStore,
        devices: useDevicesStore
    };
    return stores[kind]();
}

//Every store of the library, to empty them when the session ends
export function resetLibrary() {
    useSongsStore().reset();
    useArtistsStore().reset();
    useAlbumsStore().reset();
    useGenresStore().reset();
    usePlaylistsStore().reset();
    useRadiosStore().reset();
    useUsersStore().reset();
    useApiKeysStore().reset();
    useDevicesStore().reset();
    useListingsStore().reset();
}
