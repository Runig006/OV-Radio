import { buildQuery, callApi } from './client.js';

//The list and the detail are the library's: listEntities('playlists') and getEntity('playlists', id) in library.js

//data: {name, public, sources: [{id, type, reference, sync_removals}], removed_sources: {sourceId: 'keep' | 'remove'}}, the same to create and to edit
export function createPlaylist(data) {
    return callApi('POST', '/api/playlists', data);
}

export function updatePlaylist(playlistId, data) {
    return callApi('PUT', '/api/playlists/' + playlistId, data);
}

export function syncPlaylist(playlistId) {
    return callApi('POST', '/api/playlists/' + playlistId + '/sync');
}

//{count}: the songs only this playlist has
export function getExclusiveSongs(playlistId) {
    return callApi('GET', '/api/playlists/' + playlistId + '/exclusive-songs');
}

//The songs added to the playlist: {added, skipped}; the ones already in it are skipped. Only its owner
export function addPlaylistSongs(playlistId, songIds) {
    return callApi('POST', '/api/playlists/' + playlistId + '/songs', { song_ids: songIds });
}

//The songs taken out of the playlist, they stay in the library: {removed}
export function removePlaylistSongs(playlistId, songIds) {
    return callApi('DELETE', '/api/playlists/' + playlistId + '/songs', { song_ids: songIds });
}

//deleteSongs also deletes the songs only this playlist has
export function deletePlaylist(playlistId, deleteSongs) {
    return callApi('DELETE', '/api/playlists/' + playlistId + '?' + buildQuery({ delete_songs: deleteSongs }));
}
