import { defineStore } from 'pinia';
import { ref } from 'vue';
import { getEntity, listEntities } from '../api/library.js';
import {
    createPlaylist,
    deletePlaylist as requestDelete,
    getExclusiveSongs,
    syncPlaylist as postSync,
    updatePlaylist
} from '../api/playlists.js';

//All of them in one request: a user has a handful
const PLAYLISTS_LIMIT = 500;

export const usePlaylistsStore = defineStore('playlists', function () {
    //Order of the list, by name; null until it is loaded
    const playlistIds = ref(null);
    //Each with its song_ids in order, a song twice comes twice; the songs live in the songs store
    const playlistsById = ref({});
    //What the last sync could not list, by playlist and then by source id; '*' when the whole sync broke
    const syncErrorsByPlaylist = ref({});

    async function loadPlaylists() {
        const answer = await listEntities('playlists', { limit: PLAYLISTS_LIMIT });
        const ids = [];
        for (const playlist of answer.data) {
            playlistsById.value[playlist.id] = playlist;
            ids.push(playlist.id);
        }
        playlistIds.value = ids;
    }

    //The playlist again from the API; its songs are asked for by the page that shows them
    async function loadPlaylist(playlistId) {
        putPlaylist(await getEntity('playlists', playlistId));
    }

    //playlistId null creates it
    async function savePlaylist(playlistId, data) {
        const playlist = playlistId === null ? await createPlaylist(data) : await updatePlaylist(playlistId, data);
        putPlaylist(playlist);
        return playlist;
    }

    async function syncPlaylist(playlistId) {
        delete syncErrorsByPlaylist.value[playlistId];
        await postSync(playlistId);
        playlistsById.value[playlistId].synced_at = null;
    }

    //How many songs only this playlist has: what deleting it with its songs takes away
    async function countExclusiveSongs(playlistId) {
        const answer = await getExclusiveSongs(playlistId);
        return answer.count;
    }

    //deleteSongs also deletes the songs no other playlist has; the songs themselves are not kept
    async function deletePlaylist(playlistId, deleteSongs) {
        await requestDelete(playlistId, deleteSongs);
        removePlaylist(playlistId);
    }

    function removePlaylist(playlistId) {
        delete playlistsById.value[playlistId];
        delete syncErrorsByPlaylist.value[playlistId];
        if (playlistIds.value !== null) {
            const ids = [];
            for (const id of playlistIds.value) {
                if (id !== playlistId) {
                    ids.push(id);
                }
            }
            playlistIds.value = ids;
        }
    }

    //playlist.updated of the events socket: it comes with its entries
    function applyUpdate(playlist) {
        putPlaylist(playlist);
    }

    //A sync that broke as a whole leaves the playlist unsynced: it stops showing as syncing until asked again
    function applySyncErrors(playlistId, errors) {
        syncErrorsByPlaylist.value[playlistId] = errors;
    }

    //The saver merged a song into another of the same recording: same place, the survivor's id
    function replaceSong(songId, survivorId) {
        for (const playlist of Object.values(playlistsById.value)) {
            if (!playlist.song_ids.includes(songId)) {
                continue;
            }
            const replaced = [];
            for (const id of playlist.song_ids) {
                replaced.push(id === songId ? survivorId : id);
            }
            playlist.song_ids = replaced;
        }
    }

    //song.deleted of the events socket: every entry of the song goes
    function removeSong(songId) {
        for (const playlist of Object.values(playlistsById.value)) {
            if (!playlist.song_ids.includes(songId)) {
                continue;
            }
            const kept = [];
            for (const id of playlist.song_ids) {
                if (id !== songId) {
                    kept.push(id);
                }
            }
            playlist.song_ids = kept;
            playlist.song_count = kept.length;
        }
    }

    //Also playlists the list did not have yet, in their place by name
    function putPlaylist(playlist) {
        const isNew = playlistsById.value[playlist.id] === undefined;
        playlistsById.value[playlist.id] = playlist;
        if (isNew && playlistIds.value !== null) {
            const ids = playlistIds.value.concat([playlist.id]);
            ids.sort(function (a, b) {
                return playlistsById.value[a].name.localeCompare(playlistsById.value[b].name);
            });
            playlistIds.value = ids;
        }
    }

    function reset() {
        playlistIds.value = null;
        playlistsById.value = {};
        syncErrorsByPlaylist.value = {};
    }

    return {
        playlistIds,
        playlistsById,
        syncErrorsByPlaylist,
        loadPlaylists,
        loadPlaylist,
        savePlaylist,
        syncPlaylist,
        countExclusiveSongs,
        deletePlaylist,
        applyUpdate,
        applySyncErrors,
        replaceSong,
        removeSong,
        reset
    };
});
