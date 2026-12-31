import { defineStore } from 'pinia';
import { reactive } from 'vue';
import { scrollPlaylistSongs, scrollRows } from '../api/crud.js';
import { scrollRadioSongs } from '../api/radios.js';
import { useEntityStore } from './library.js';
import { useToastStore } from './toasts.js';

//Rows asked for on every scroll stretch, and the most the backend gives at once
const STRETCH_SIZE = 60;
const MAX_LIMIT = 500;
//Changes come in bursts: the open lists are read again once for all the ones of this time
const REFRESH_DELAY_MS = 500;

//A list of the rows of one kind, read with scrollRows
function sourceOf(kind) {
    return {
        kind: kind,
        read: function (parameters) {
            return scrollRows(kind, parameters);
        }
    };
}

//What a list can be of, by key
const SOURCES = {
    songs: sourceOf('songs'),
    artists: sourceOf('artists'),
    albums: sourceOf('albums'),
    genres: sourceOf('genres'),
    playlists: sourceOf('playlists'),
    radios: sourceOf('radios'),
    users: sourceOf('users'),
    'api-keys': sourceOf('api-keys'),
    devices: sourceOf('devices'),
    //A song can come twice in a playlist
    'playlist-songs': {
        kind: 'songs',
        hasRepeats: true,
        read: function (parameters) {
            return scrollPlaylistSongs(parameters);
        }
    },
    //The queue of a radio: its page also says how each song came in, kept in listing.origins and not in the songs store
    'radio-songs': {
        kind: 'songs',
        read: function (parameters) {
            return scrollRadioSongs(parameters);
        }
    }
};

//What a list never opened shows
const CLOSED = {
    source: null,
    query: {},
    ids: [],
    origins: {},
    cursor: null,
    total: null,
    isOpen: false,
    isLoading: false,
    isRefreshing: false,
    error: null
};

//Reads stretches of rows from the cursor, into the store of their kind; wanted is how many rows to get at most
async function readRows(listing, cursor, wanted) {
    const source = SOURCES[listing.source];
    const store = useEntityStore(source.kind);
    const ids = [];
    const origins = {};
    let nextCursor = cursor;
    let total = null;
    do {
        const page = await source.read({
            ...listing.query,
            cursor: nextCursor,
            limit: Math.min(wanted - ids.length, MAX_LIMIT)
        });
        for (const row of page.items) {
            store.put(row);
            ids.push(row.id);
        }
        //Only a list whose rows come with a place of their own (the queue of a radio) has origins
        Object.assign(origins, page.origins);
        total = page.total;
        nextCursor = page.next_cursor;
    } while (nextCursor !== null && ids.length < wanted);
    return {
        ids: ids,
        origins: origins,
        cursor: nextCursor,
        total: total
    };
}

//Every list of the app, by key ("library:songs"): its ids in the order of the backend and the cursor of the next
//stretch; the rows live in the store of their kind
export const useListingsStore = defineStore('listings', function () {
    const listings = reactive({});
    //The read under way of each list, for who has to wait for it
    const runningReads = {};
    let refreshTimer = null;

    function of(key) {
        return listings[key] ?? CLOSED;
    }

    //The rows of the list, in its order; a row not in the store yet is skipped
    function rowsOf(key) {
        const listing = of(key);
        if (listing.source === null) {
            return [];
        }
        const store = useEntityStore(SOURCES[listing.source].kind);
        const rows = [];
        for (const id of listing.ids) {
            if (store.byId[id] !== undefined) {
                rows.push(store.byId[id]);
            }
        }
        return rows;
    }

    //A list that is not open has nothing to ask for
    function hasMore(key) {
        const listing = of(key);
        if (listing.source === null) {
            return false;
        }
        return listing.total === null || listing.cursor !== null;
    }

    //Opens the list; the same source and query as the one there is only read again
    function open(key, source, query) {
        const existing = listings[key];
        const isSame = existing !== undefined && existing.source === source;
        if (isSame && JSON.stringify(existing.query) === JSON.stringify(query)) {
            existing.isOpen = true;
            return refresh(key);
        }
        listings[key] = {
            source: source,
            query: query,
            ids: [],
            origins: {},
            cursor: null,
            total: null,
            isOpen: true,
            isLoading: false,
            isRefreshing: false,
            needsRefresh: false,
            error: null,
            version: (existing?.version ?? 0) + 1
        };
        return readStretch(key, false, STRETCH_SIZE);
    }

    //It keeps what it loaded, for when it is opened again
    function close(key) {
        if (listings[key] !== undefined) {
            listings[key].isOpen = false;
        }
    }

    function loadMore(key) {
        if (hasMore(key)) {
            return readStretch(key, false, STRETCH_SIZE);
        }
        return Promise.resolve();
    }

    //Reads again the rows that are there, from the top
    function refresh(key) {
        const listing = listings[key];
        return readStretch(key, true, Math.max(listing.ids.length, STRETCH_SIZE));
    }

    //One read at a time per list; a refresh asked meanwhile runs once the read ends
    function readStretch(key, isRefresh, wanted) {
        const listing = listings[key];
        if (listing.isLoading) {
            if (isRefresh) {
                listing.needsRefresh = true;
            }
            return runningReads[key];
        }
        runningReads[key] = runStretch(key, isRefresh, wanted);
        return runningReads[key];
    }

    async function runStretch(key, isRefresh, wanted) {
        const listing = listings[key];
        const version = listing.version;
        listing.isLoading = true;
        listing.isRefreshing = isRefresh;
        listing.error = null;
        try {
            const result = await readRows(listing, isRefresh ? null : listing.cursor, wanted);
            if (listings[key]?.version !== version) {
                return;
            }
            const merged = isRefresh ? [] : listing.ids.slice();
            const seen = new Set(merged);
            const source = SOURCES[listing.source];
            for (const id of result.ids) {
                if (source.hasRepeats === true || !seen.has(id)) {
                    merged.push(id);
                    seen.add(id);
                }
            }
            listing.ids = merged;
            listing.origins = isRefresh ? result.origins : { ...listing.origins, ...result.origins };
            listing.cursor = result.cursor;
            listing.total = result.total;
        } catch (requestError) {
            listing.error = requestError;
            //A list that is no longer wanted fails in silence
            if (listings[key]?.version === version) {
                useToastStore().showError(requestError);
            }
        } finally {
            if (listings[key]?.version === version) {
                listing.isLoading = false;
                listing.isRefreshing = false;
            }
        }
        if (listings[key]?.version === version && listing.needsRefresh) {
            listing.needsRefresh = false;
            await runStretch(key, true, Math.max(listing.ids.length, STRETCH_SIZE));
        }
    }

    //Asks for the rows until there are count of them, when the backend has more
    async function loadUpTo(key, count) {
        const listing = of(key);
        if (listing.isLoading) {
            await runningReads[key];
        }
        if (listing.cursor !== null && listing.ids.length < count) {
            await readStretch(key, false, count - listing.ids.length);
        }
        return listing.ids;
    }

    //Whether an open list of that kind has the row
    function isShown(kind, id) {
        for (const listing of Object.values(listings)) {
            if (listing.isOpen && SOURCES[listing.source].kind === kind && listing.ids.includes(id)) {
                return true;
            }
        }
        return false;
    }

    function findOpenSongsKey() {
        for (const [key, listing] of Object.entries(listings)) {
            if (listing.isOpen && SOURCES[listing.source].kind === 'songs') {
                return key;
            }
        }
        return null;
    }

    //Not a poll: it only runs after a message of the WS
    function refreshOpenSoon() {
        if (refreshTimer !== null) {
            return;
        }
        refreshTimer = setTimeout(function () {
            refreshTimer = null;
            for (const key of Object.keys(listings)) {
                if (listings[key].isOpen) {
                    refresh(key);
                }
            }
        }, REFRESH_DELAY_MS);
    }

    function reset() {
        clearTimeout(refreshTimer);
        refreshTimer = null;
        for (const key of Object.keys(listings)) {
            delete listings[key];
        }
    }

    return {
        listings,
        of,
        rowsOf,
        hasMore,
        open,
        close,
        loadMore,
        refresh,
        loadUpTo,
        isShown,
        findOpenSongsKey,
        refreshOpenSoon,
        reset
    };
});
