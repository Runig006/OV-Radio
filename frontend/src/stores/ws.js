import { defineStore } from 'pinia';
import { handleAppError } from '../errors.js';
import {
    useAlbumsStore,
    useArtistsStore,
    useGenresStore,
    usePlaylistsStore,
    useRadiosStore,
    useSongsStore
} from './library.js';
import { useListingsStore } from './listings.js';

//After the socket drops, try again this long after; not a poll, only a reconnection
const RECONNECT_DELAY_MS = 3000;
//The backend closes with it when there is no session: no point reconnecting
const POLICY_VIOLATION_CODE = 1008;
const NOT_FOUND_STATUS = 404;
//The store of each kind the backend announces
const KIND_STORES = {
    songs: useSongsStore,
    artists: useArtistsStore,
    albums: useAlbumsStore,
    genres: useGenresStore,
    playlists: usePlaylistsStore,
    radios: useRadiosStore
};

//The WS of the backend: it says which rows changed, and the ones the stores hold are read again
export const useWsStore = defineStore('ws', function () {
    const listings = useListingsStore();
    let socket = null;
    let reconnectTimer = null;
    //False after disconnect(): a close then is wanted, not a drop
    let isWanted = false;
    //The ids still to read of each kind: what arrives while a read runs goes in the next one
    const waitingIds = {};
    const readingKinds = new Set();
    //The pages that follow a kind with no store (works): {[kind]: Set of callbacks}, each called with the change
    const listeners = {};
    for (const kind of Object.keys(KIND_STORES)) {
        waitingIds[kind] = new Set();
    }

    function connect() {
        if (isWanted) {
            return;
        }
        isWanted = true;
        openSocket();
    }

    function disconnect() {
        isWanted = false;
        clearTimeout(reconnectTimer);
        for (const kind of Object.keys(waitingIds)) {
            waitingIds[kind].clear();
        }
        if (socket !== null) {
            socket.close();
            socket = null;
        }
    }

    function openSocket() {
        const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
        socket = new WebSocket(protocol + '//' + location.host + '/api/ws');
        socket.addEventListener('open', onOpen);
        socket.addEventListener('message', onMessage);
        socket.addEventListener('close', onClose);
    }

    function onOpen() {
        //What changed while there was no socket was missed, so the open lists are asked again
        listings.refreshOpenSoon();
        //The page of a playlist waits for the end of its sync there
        const playlists = KIND_STORES.playlists();
        for (const id of Object.keys(playlists.byId)) {
            waitingIds.playlists.add(Number(id));
        }
        readWaitingRows('playlists').catch(handleAppError);
        //A radio may have started or ended a work while there was no socket
        const radios = KIND_STORES.radios();
        for (const id of Object.keys(radios.byId)) {
            waitingIds.radios.add(Number(id));
        }
        readWaitingRows('radios').catch(handleAppError);
        //And the pages that follow a kind read theirs again
        for (const kind of Object.keys(listeners)) {
            callListeners({ kind: kind, saved: [], deleted: [] });
        }
    }

    function onClose(event) {
        //An old socket, closed by disconnect()
        if (event.target !== socket) {
            return;
        }
        socket = null;
        if (event.code === POLICY_VIOLATION_CODE) {
            isWanted = false;
            return;
        }
        reconnectTimer = setTimeout(openSocket, RECONNECT_DELAY_MS);
    }

    //A page that follows a kind with no store; it stops with unlisten when it goes
    function listen(kind, callback) {
        if (listeners[kind] === undefined) {
            listeners[kind] = new Set();
        }
        listeners[kind].add(callback);
    }

    function unlisten(kind, callback) {
        if (listeners[kind] !== undefined) {
            listeners[kind].delete(callback);
        }
    }

    function callListeners(change) {
        if (listeners[change.kind] === undefined) {
            return;
        }
        for (const callback of listeners[change.kind]) {
            callback(change);
        }
    }

    function onMessage(message) {
        const change = JSON.parse(message.data);
        const kind = change.kind;
        if (KIND_STORES[kind] === undefined) {
            callListeners(change);
            return;
        }
        const store = KIND_STORES[kind]();
        for (const id of change.deleted) {
            store.forget(id);
        }
        for (const id of change.saved) {
            //A row nobody has read is not asked for; the rows of the open lists come with their refresh
            if (store.byId[id] !== undefined && !listings.isShown(kind, id)) {
                waitingIds[kind].add(id);
            }
        }
        readWaitingRows(kind).catch(handleAppError);
        //The order, the filters and the counts are of the backend: the open lists are asked again
        listings.refreshOpenSoon();
    }

    async function readWaitingRows(kind) {
        if (readingKinds.has(kind)) {
            return;
        }
        readingKinds.add(kind);
        const store = KIND_STORES[kind]();
        try {
            while (waitingIds[kind].size > 0) {
                const ids = Array.from(waitingIds[kind]);
                waitingIds[kind].clear();
                try {
                    await store.fetch(ids);
                } catch (error) {
                    if (error.statusCode !== NOT_FOUND_STATUS) {
                        throw error;
                    }
                    //One of them is gone already, and the backend answers none of the batch
                    await readOneByOne(store, ids);
                }
            }
        } finally {
            readingKinds.delete(kind);
        }
    }

    async function readOneByOne(store, ids) {
        for (const id of ids) {
            try {
                await store.fetch([id]);
            } catch (error) {
                if (error.statusCode !== NOT_FOUND_STATUS) {
                    throw error;
                }
                store.forget(id);
            }
        }
    }

    return { connect, disconnect, listen, unlisten };
});
