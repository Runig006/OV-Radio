import { defineStore } from 'pinia';
import { handleAppError } from '../errors.js';
import { useAlbumsStore, useArtistsStore, useGenresStore, usePlaylistsStore, useSongsStore } from './library.js';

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
    playlists: usePlaylistsStore
};

//The WS of the backend: it says which rows changed, and the ones the stores hold are read again
export const useWsStore = defineStore('ws', function () {
    let socket = null;
    let reconnectTimer = null;
    //False after disconnect(): a close then is wanted, not a drop
    let isWanted = false;
    //The ids still to read of each kind: what arrives while a read runs goes in the next one
    const waitingIds = {};
    const readingKinds = new Set();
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
        //What changed while there was no socket was missed, so each kind is read again
        for (const kind of Object.keys(KIND_STORES)) {
            const store = KIND_STORES[kind]();
            if (store.isLoaded) {
                store.load(false, true).catch(handleAppError);
            } else {
                for (const id of Object.keys(store.byId)) {
                    waitingIds[kind].add(Number(id));
                }
                readWaitingRows(kind).catch(handleAppError);
            }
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

    function onMessage(message) {
        const change = JSON.parse(message.data);
        const kind = change.kind;
        const store = KIND_STORES[kind]();
        for (const id of change.deleted) {
            store.forget(id);
        }
        for (const id of change.saved) {
            //A row nobody has read is not asked for
            if (store.isLoaded || store.byId[id] !== undefined) {
                waitingIds[kind].add(id);
            }
        }
        readWaitingRows(kind).catch(handleAppError);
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

    return { connect, disconnect };
});
