import { defineStore } from 'pinia';
import { ref } from 'vue';
import { useAdditionsStore } from './additions.js';
import { useAlbumsStore, useArtistsStore, useSongsStore } from './entities.js';
import { useListingsStore } from './listings.js';
import { useLogsStore } from './logs.js';
import { usePlaylistsStore } from './playlists.js';
import { useSettingsStore } from './settings.js';
import { useWorkersStore } from './workers.js';

//After the socket drops, try again this long after; not a poll, only a reconnection
const RECONNECT_DELAY_MS = 3000;
//The API closes with it when the session is gone: no point reconnecting
const POLICY_VIOLATION_CODE = 1008;

//The events socket of the API: every change of songs, playlists and settings, and every log line, comes here
export const useEventsStore = defineStore('events', function () {
    const isConnected = ref(false);
    let socket = null;
    let reconnectTimer = null;
    //False after disconnect(): a close then is wanted, not a drop
    let isWanted = false;
    //After a drop, what changed meanwhile was missed: the opened playlists reload
    let hasDropped = false;

    function connect() {
        if (isWanted) {
            return;
        }
        isWanted = true;
        open();
    }

    function disconnect() {
        isWanted = false;
        clearTimeout(reconnectTimer);
        if (socket !== null) {
            socket.close();
            socket = null;
        }
    }

    function open() {
        const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
        socket = new WebSocket(protocol + '//' + location.host + '/api/events');
        socket.addEventListener('open', onOpen);
        socket.addEventListener('message', onMessage);
        socket.addEventListener('close', onClose);
    }

    function onOpen() {
        isConnected.value = true;
        if (hasDropped) {
            hasDropped = false;
            reloadOpened();
        }
    }

    function onClose(event) {
        isConnected.value = false;
        socket = null;
        if (!isWanted || event.code === POLICY_VIOLATION_CODE) {
            isWanted = false;
            return;
        }
        hasDropped = true;
        reconnectTimer = setTimeout(open, RECONNECT_DELAY_MS);
    }

    function onMessage(message) {
        const { event, data } = JSON.parse(message.data);
        const songs = useSongsStore();
        const artists = useArtistsStore();
        const albums = useAlbumsStore();
        const listings = useListingsStore();
        const playlists = usePlaylistsStore();
        switch (event) {
            case 'song.created':
                songs.put([data]);
                listings.add('songs', data.id);
                break;
            case 'song.updated':
                songs.put([data]);
                break;
            case 'song.deleted':
                listings.remove('songs', data.id);
                playlists.removeSong(data.id);
                songs.forget(data.id);
                break;
            case 'song.merged':
                listings.replace('songs', data.id, data.survivor_id);
                playlists.replaceSong(data.id, data.survivor_id);
                songs.forget(data.id);
                break;
            case 'artist.updated':
                artists.put([data]);
                break;
            case 'artist.merged':
                listings.replace('artists', data.id, data.survivor_id);
                artists.forget(data.id);
                break;
            case 'artist.deleted':
                listings.remove('artists', data.id);
                artists.forget(data.id);
                break;
            case 'album.updated':
                albums.put([data]);
                break;
            case 'album.merged':
                listings.replace('albums', data.id, data.survivor_id);
                albums.forget(data.id);
                break;
            case 'album.deleted':
                listings.remove('albums', data.id);
                albums.forget(data.id);
                break;
            case 'playlist.updated':
                playlists.applyUpdate(data);
                break;
            case 'song_addition.updated':
                useAdditionsStore().applyUpdate(data);
                break;
            case 'playlist.sync_failed':
                playlists.applySyncErrors(data.playlist_id, data.errors);
                break;
            case 'settings.updated':
                useSettingsStore().applyUpdate(data);
                break;
            case 'log.created':
                useLogsStore().addLive(data);
                break;
            case 'worker.updated':
                useWorkersStore().applyUpdate(data);
                break;
        }
    }

    //What changed while the socket was down was missed: the playlists come again
    function reloadOpened() {
        const playlists = usePlaylistsStore();
        if (playlists.playlistIds !== null) {
            playlists.loadPlaylists().catch(function () {});
        }
    }

    return {
        isConnected,
        connect,
        disconnect
    };
});
