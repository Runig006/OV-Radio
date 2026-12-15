import { defineStore } from 'pinia';
import { reactive } from 'vue';
import { listEntities } from '../api/library.js';
import { useEntityStore } from './entities.js';

//Rows asked for on every scroll stretch
const STRETCH_SIZE = 60;
//What a listing that was never opened shows
const CLOSED = {
    kind: null,
    ids: [],
    offset: 0,
    total: null,
    isLoading: false,
    error: null,
    query: {}
};
//Query keys that only order the list: a listing with nothing else shows the whole kind
const ORDER_KEYS = ['sort', 'direction'];

//Every list of the library, by key ("library:songs", "albums:12"): the ids in the order the API gave them, the rows
//live in the store of their kind. A listing keeps what it loaded while its query stays the same
export const useListingsStore = defineStore('listings', function () {
    const listings = reactive({});

    function of(key) {
        return listings[key] ?? CLOSED;
    }

    function hasMore(key) {
        const listing = of(key);
        return listing.total === null || listing.offset < listing.total;
    }

    //A new query starts the list over; the same one keeps what is loaded
    function open(key, kind, query) {
        const listing = listings[key];
        if (listing !== undefined && listing.kind === kind && sameQuery(listing.query, query)) {
            return Promise.resolve();
        }
        listings[key] = {
            kind: kind,
            ids: [],
            offset: 0,
            total: null,
            isLoading: false,
            error: null,
            query: { ...query },
            //Goes up on every restart: an answer for the old query that arrives late is dropped
            requestNumber: listing === undefined ? 0 : listing.requestNumber + 1
        };
        return loadMore(key);
    }

    //Changes part of the query and starts the list over
    function setQuery(key, changes) {
        const listing = listings[key];
        return open(key, listing.kind, { ...listing.query, ...changes });
    }

    async function loadMore(key) {
        const listing = listings[key];
        if (listing === undefined || listing.isLoading || !hasMore(key)) {
            return;
        }
        const number = listing.requestNumber;
        listing.isLoading = true;
        listing.error = null;
        try {
            const stretch = await listEntities(listing.kind, {
                ...listing.query,
                offset: listing.offset,
                limit: STRETCH_SIZE
            });
            if (number !== listings[key].requestNumber) {
                return;
            }
            useEntityStore(listing.kind).put(stretch.data);
            const shown = new Set(listing.ids);
            const newIds = [];
            for (const row of stretch.data) {
                //Rows that moved on the server can come again; the set keeps them from showing twice
                if (!shown.has(row.id)) {
                    shown.add(row.id);
                    newIds.push(row.id);
                }
            }
            //One assignment per stretch instead of one reactive change per row
            listing.ids = listing.ids.concat(newIds);
            listing.offset += stretch.data.length;
            listing.total = stretch.meta.total;
            if (stretch.data.length === 0) {
                //An empty stretch ends the list, whatever the total said
                listing.total = listing.offset;
            }
        } catch (requestError) {
            if (number === listings[key].requestNumber) {
                listing.error = requestError;
            }
            throw requestError;
        } finally {
            if (number === listings[key].requestNumber) {
                listing.isLoading = false;
            }
        }
    }

    //A new row of the events socket: the listings that show the whole kind count it, and put it first when they
    //show the newest first
    function add(kind, id) {
        for (const listing of Object.values(listings)) {
            if (listing.kind !== kind || listing.total === null || listing.ids.includes(id) || isNarrowed(listing)) {
                continue;
            }
            listing.total += 1;
            if (listing.query.sort === 'created_at' && listing.query.direction === 'desc') {
                listing.ids = [id].concat(listing.ids);
                //The new row shifts the server list by one
                listing.offset += 1;
            }
        }
    }

    //A row deleted: it leaves every listing of its kind
    function remove(kind, id) {
        for (const listing of Object.values(listings)) {
            const index = listing.kind === kind ? listing.ids.indexOf(id) : -1;
            if (index === -1) {
                continue;
            }
            const ids = listing.ids.slice();
            ids.splice(index, 1);
            listing.ids = ids;
            listing.total -= 1;
            listing.offset -= 1;
        }
    }

    //A row merged into another: the survivor takes its place, once
    function replace(kind, id, survivorId) {
        for (const listing of Object.values(listings)) {
            const index = listing.kind === kind ? listing.ids.indexOf(id) : -1;
            if (index === -1) {
                continue;
            }
            const ids = listing.ids.slice();
            if (ids.includes(survivorId)) {
                ids.splice(index, 1);
                listing.total -= 1;
                listing.offset -= 1;
            } else {
                ids[index] = survivorId;
            }
            listing.ids = ids;
        }
    }

    function reset() {
        for (const key of Object.keys(listings)) {
            delete listings[key];
        }
    }

    return {
        listings,
        of,
        hasMore,
        open,
        setQuery,
        loadMore,
        add,
        remove,
        replace,
        reset
    };
});

function sameQuery(first, second) {
    return JSON.stringify(first) === JSON.stringify(second);
}

//A search or a filter: a new row may not belong to it
function isNarrowed(listing) {
    for (const [name, value] of Object.entries(listing.query)) {
        if (!ORDER_KEYS.includes(name) && value !== '' && value !== null && value !== undefined) {
            return true;
        }
    }
    return false;
}
