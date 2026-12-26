import { callApi } from './client.js';

//The playlists themselves are read and saved with api/crud.js; these are the routes they have of their own

//Queues the sync of every source of the playlist, or of the one asked for: 202 {queued: n}; a source already queued or
//running is not queued again
export function syncPlaylist(playlistId, sourceId) {
    const body = { id: playlistId };
    if (sourceId !== undefined) {
        body.source_id = sourceId;
    }
    return callApi('POST', '/api/playlists/sync', body);
}

//A new private playlist of the user with the songs the queue of the radio has now, in its order: a copy that does not
//follow the radio. Anybody who sees the radio may, with playlists.create. Answers the playlist
export function makePlaylistFromRadio(radioId, name) {
    return callApi('POST', '/api/playlists/from-radio', { id: radioId, name: name });
}

//The songs go to the end of the playlist, by hand; the ones it has already are skipped: {added: n}
export function addPlaylistSongs(playlistId, songIds) {
    return callApi('POST', '/api/playlists/songs/add', { id: playlistId, song_ids: songIds });
}

//Every entry of the songs leaves the playlist and the songs stay in the library: {removed: n}
export function removePlaylistSongs(playlistId, songIds) {
    return callApi('DELETE', '/api/playlists/songs/remove', { id: playlistId, song_ids: songIds });
}

//The users whose name has the text, as [{id, name}]: who a playlist can be shared with. Anyone who sees the library may
//ask; the rest of the users stays for whoever manages them
export function searchUserNames(search) {
    return callApi('QUERY', '/api/users/names', { search: search });
}
