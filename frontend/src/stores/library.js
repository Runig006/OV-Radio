import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import { deleteRows, findRows, saveRows, scrollRows } from '../api/crud.js';
import { FILE_STATUS } from '../fileStatus.js';
import { SONG_STATUS } from '../songStatus.js';

//Rows asked for in one scroll stretch, and ids asked for in one find
const SCROLL_SIZE = 500;
const FIND_SIZE = 100;
//No library is bigger than this for now: a guard against a loop
const MAX_PAGES = 400;
//InfoStatus of the backend
const INFO_STATUS_PENDING = 1;
const INFO_STATUS_FAILED = 3;

//The backend keeps files as '<storage>://<key>' and has no route that serves them yet: no picture is shown until it has
export function coverUrl(reference) {
    return null;
}

//The status the cards and windows draw, from the two statuses of the backend
function toCardStatus(row) {
    switch (row.file_status) {
        case FILE_STATUS.PENDING:
            return SONG_STATUS.PLACE_PENDING;
        case FILE_STATUS.DOWNLOADING:
            return SONG_STATUS.DOWNLOADING;
        case FILE_STATUS.ALTERED:
            return SONG_STATUS.ALTERED;
        case FILE_STATUS.FAILED:
            return SONG_STATUS.FAILED;
        case FILE_STATUS.MISSING:
            return SONG_STATUS.MISSING;
        default:
            break;
    }
    if (row.info_status === INFO_STATUS_FAILED) {
        return SONG_STATUS.TAG_FAILED;
    }
    if (row.info_status === INFO_STATUS_PENDING) {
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
        status: toCardStatus(row),
        cover: coverUrl(row.cover),
        edited_at: row.manual_edited_at,
        year: null,
        failure: null,
        tag_hint: null
    };
}

function normalizeArtist(row) {
    return { ...row, external_ids: row.external_ids ?? [], image: coverUrl(row.image) };
}

function normalizeAlbum(row) {
    return { ...row, external_ids: row.external_ids ?? [], image: coverUrl(row.cover) };
}

function normalizeGenre(row) {
    return { ...row, external_ids: row.external_ids ?? [], aliases: row.aliases ?? [] };
}

function normalizePlaylist(row) {
    const entries = row.playlist_songs ?? [];
    const songIds = [];
    for (const entry of entries) {
        songIds.push(entry.song_id);
    }
    return { ...row, sources: row.sources ?? [], entries: entries, song_ids: songIds, song_count: songIds.length };
}

function keep(row) {
    return row;
}

//What a row changed for: the scroll rows carry no relations, so a row is asked again only when this changes
function signatureOf(row) {
    return [row.updated_at, row.file_status, row.info_status].join('|');
}

//Every row of a kind, by id. The whole kind is read once (scroll for the ids and columns, find for the relations) and
//read again by load(); the views filter, sort and group what is here, as the backend has no filters yet.
//onPut(row) lets a kind hand the rows it carries inside to the store of their own kind
function createKindStore(kind, normalize, onPut) {
    return defineStore(kind, function () {
        const byId = ref({});
        //The ids of the kind in id order, as the last load saw them
        const ids = ref([]);
        const isLoaded = ref(false);
        const isLoading = ref(false);
        const error = ref(null);
        const signatures = new Map();
        let running = null;

        const rows = computed(function () {
            const list = [];
            for (const id of ids.value) {
                if (byId.value[id] !== undefined) {
                    list.push(byId.value[id]);
                }
            }
            return list;
        });

        function put(row) {
            const normalized = normalize(row);
            byId.value[row.id] = normalized;
            if (onPut !== undefined) {
                onPut(row);
            }
            return normalized;
        }

        //A row that came inside another one: kept only when the store has no row of it yet, so it never replaces a whole one
        function putNested(row) {
            if (row !== null && row !== undefined && byId.value[row.id] === undefined) {
                byId.value[row.id] = normalize(row);
            }
        }

        function forget(id) {
            delete byId.value[id];
            signatures.delete(id);
            const index = ids.value.indexOf(id);
            if (index !== -1) {
                const rest = ids.value.slice();
                rest.splice(index, 1);
                ids.value = rest;
            }
        }

        async function readAll() {
            const all = [];
            let afterId = null;
            for (let page = 0; page < MAX_PAGES; page++) {
                const stretch = await scrollRows(kind, afterId, SCROLL_SIZE);
                all.push(...stretch.items);
                afterId = stretch.next_after_id;
                if (afterId === null) {
                    break;
                }
            }
            return all;
        }

        async function readDetails(wanted) {
            for (let start = 0; start < wanted.length; start += FIND_SIZE) {
                const found = await findRows(kind, wanted.slice(start, start + FIND_SIZE));
                for (const row of found) {
                    put(row);
                }
            }
        }

        //force asks for the relations of every row again, silent keeps isLoading off (a refresh nobody asked for)
        function load(force, silent) {
            if (running !== null) {
                return running;
            }
            running = doLoad(force === true, silent === true).finally(function () {
                running = null;
            });
            return running;
        }

        async function doLoad(force, silent) {
            if (!silent) {
                isLoading.value = true;
            }
            try {
                const all = await readAll();
                const wanted = [];
                const present = new Set();
                const newSignatures = new Map();
                for (const row of all) {
                    present.add(row.id);
                    newSignatures.set(row.id, signatureOf(row));
                    if (force || signatures.get(row.id) !== signatureOf(row) || byId.value[row.id] === undefined) {
                        wanted.push(row.id);
                    }
                }
                await readDetails(wanted);
                for (const id of Object.keys(byId.value)) {
                    if (!present.has(Number(id))) {
                        delete byId.value[id];
                    }
                }
                signatures.clear();
                for (const [id, signature] of newSignatures) {
                    signatures.set(id, signature);
                }
                const newIds = [];
                for (const row of all) {
                    newIds.push(row.id);
                }
                ids.value = newIds;
                error.value = null;
                isLoaded.value = true;
            } catch (requestError) {
                error.value = requestError;
                throw requestError;
            } finally {
                isLoading.value = false;
            }
        }

        //Loads the kind once; the views that need it all call this
        async function ensureLoaded() {
            if (!isLoaded.value) {
                await load(false, false);
            }
        }

        //Rows by id from the backend, with their relations, into the store; a row of the list that was not there is added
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
                    if (!ids.value.includes(row.id)) {
                        ids.value = ids.value.concat([row.id]);
                    }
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

        function reset() {
            byId.value = {};
            ids.value = [];
            signatures.clear();
            isLoaded.value = false;
            isLoading.value = false;
            error.value = null;
        }

        return {
            byId,
            ids,
            rows,
            isLoaded,
            isLoading,
            error,
            put,
            putNested,
            forget,
            load,
            ensureLoaded,
            fetch,
            save,
            remove,
            reset
        };
    });
}

export const useArtistsStore = createKindStore('artists', normalizeArtist);

export const useGenresStore = createKindStore('genres', normalizeGenre);

//An album comes with its artist
export const useAlbumsStore = createKindStore('albums', normalizeAlbum, function (row) {
    useArtistsStore().putNested(row.artist);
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
        albums.putNested(entry.album);
    }
    for (const link of row.genre_songs ?? []) {
        genres.putNested(link.genre);
    }
});

export const usePlaylistsStore = createKindStore('playlists', normalizePlaylist);

export const useUsersStore = createKindStore('users', keep);

export const useApiKeysStore = createKindStore('api-keys', keep);

//The store of each kind of the library
export function useEntityStore(kind) {
    const stores = {
        songs: useSongsStore,
        artists: useArtistsStore,
        albums: useAlbumsStore,
        genres: useGenresStore
    };
    return stores[kind]();
}

//How many songs each artist, album and genre has: {artists: {id: count}, albums: {...}, genres: {...}}, from the songs
//loaded; the backend has no count
export function useSongCounts() {
    const songs = useSongsStore();
    return computed(function () {
        const counts = { artists: {}, albums: {}, genres: {} };
        for (const song of songs.rows) {
            for (const artistId of song.artist_ids) {
                counts.artists[artistId] = (counts.artists[artistId] ?? 0) + 1;
            }
            if (song.album_id !== null) {
                counts.albums[song.album_id] = (counts.albums[song.album_id] ?? 0) + 1;
            }
            for (const genreId of song.genre_ids) {
                counts.genres[genreId] = (counts.genres[genreId] ?? 0) + 1;
            }
        }
        return counts;
    });
}

//Every store of the library, to empty them when the session ends
export function resetLibrary() {
    useSongsStore().reset();
    useArtistsStore().reset();
    useAlbumsStore().reset();
    useGenresStore().reset();
    usePlaylistsStore().reset();
    useUsersStore().reset();
    useApiKeysStore().reset();
}
