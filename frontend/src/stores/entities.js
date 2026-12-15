import { defineStore } from 'pinia';
import { ref } from 'vue';
import { listEntities } from '../api/library.js';

//Ids asked for in one request at most
const BATCH_SIZE = 100;

//Every row of a kind the front has seen, by id: lists and pages keep only ids and read the rows here, so a row the
//events socket changes is changed everywhere at once. ensure() asks the API for the ids it lacks; the ones asked in
//the same tick go in one request. related(rows) asks for what the rows point to: a song's album and artists
function createEntityStore(kind, related) {
    return defineStore(kind, function () {
        const byId = ref({});
        //Ids asked for and not answered yet, each with the request that brings it
        const requests = new Map();
        let queued = [];
        let batch = null;

        function put(rows) {
            for (const row of rows) {
                byId.value[row.id] = row;
            }
            if (related !== undefined) {
                related(rows).catch(function () {});
            }
        }

        function forget(id) {
            delete byId.value[id];
        }

        //Resolves once every id given is in the store, or is known not to exist
        function ensure(ids) {
            const waiting = [];
            for (const id of ids) {
                if (id === null || id === undefined || byId.value[id] !== undefined) {
                    continue;
                }
                if (!requests.has(id)) {
                    requests.set(id, schedule(id));
                }
                waiting.push(requests.get(id));
            }
            return Promise.all(waiting);
        }

        //The row of one id, from the store or the API; undefined when it does not exist
        async function ensureOne(id) {
            await ensure([id]);
            return byId.value[id];
        }

        function schedule(id) {
            queued.push(id);
            if (batch === null) {
                batch = Promise.resolve().then(flush);
            }
            return batch;
        }

        async function flush() {
            const ids = queued;
            queued = [];
            batch = null;
            try {
                for (let start = 0; start < ids.length; start += BATCH_SIZE) {
                    const chunk = ids.slice(start, start + BATCH_SIZE);
                    const answer = await listEntities(kind, { ids: chunk, limit: chunk.length });
                    put(answer.data);
                }
            } finally {
                for (const id of ids) {
                    requests.delete(id);
                }
            }
        }

        function reset() {
            byId.value = {};
        }

        return {
            byId,
            put,
            forget,
            ensure,
            ensureOne,
            reset
        };
    });
}

export const useArtistsStore = createEntityStore('artists');

export const useGenresStore = createEntityStore('genres');

//An album needs its artist for its line
export const useAlbumsStore = createEntityStore('albums', function (albums) {
    const artistIds = [];
    for (const album of albums) {
        artistIds.push(album.extras.artist_id);
    }
    return useArtistsStore().ensure(artistIds);
});

//A song needs its album, its artists and its genres for its card
export const useSongsStore = createEntityStore('songs', function (songs) {
    const albumIds = [];
    const artistIds = [];
    const genreIds = [];
    for (const song of songs) {
        albumIds.push(song.album_id);
        artistIds.push(...song.artist_ids);
        genreIds.push(...song.genre_ids);
    }
    return Promise.all([
        useAlbumsStore().ensure(albumIds),
        useArtistsStore().ensure(artistIds),
        useGenresStore().ensure(genreIds)
    ]);
});

//The store of each kind of the library API
export function useEntityStore(kind) {
    const stores = {
        songs: useSongsStore,
        artists: useArtistsStore,
        albums: useAlbumsStore,
        genres: useGenresStore
    };
    return stores[kind]();
}
