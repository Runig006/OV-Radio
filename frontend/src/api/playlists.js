import { callApi } from './client.js';

//The playlists themselves are read and saved with api/crud.js; this is the only route they have of their own

//Queues the sync of every source of the playlist, or of the one asked for: 202 {queued: n}; a source already queued or
//running is not queued again
export function syncPlaylist(playlistId, sourceId) {
    const body = { id: playlistId };
    if (sourceId !== undefined) {
        body.source_id = sourceId;
    }
    return callApi('POST', '/api/playlists/sync', body);
}
