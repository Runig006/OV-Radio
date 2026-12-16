import { callApi } from './client.js';

//Every model of the backend answers the same four routes under /api/<kind>: songs, artists, albums, genres,
//playlists, users, settings and api-keys

//A stretch of the rows by id, columns only: {items: [row], next_after_id}; next_after_id is null at the end
export function scrollRows(kind, afterId, limit) {
    return callApi('QUERY', '/api/' + kind + '/scroll', { after_id: afterId ?? null, limit: limit });
}

//The rows by id with their relations; a 404 when an id does not exist
export function findRows(kind, ids) {
    return callApi('QUERY', '/api/' + kind + '/find', { ids: ids });
}

//An item with an id updates that row with the fields it carries, one without an id creates it; the saved rows come
//back in the same order
export function saveRows(kind, items) {
    return callApi('POST', '/api/' + kind + '/save', items);
}

export function deleteRows(kind, ids) {
    return callApi('DELETE', '/api/' + kind + '/delete', { ids: ids });
}
