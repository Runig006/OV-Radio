import { callApi } from './client.js';

//Every model of the backend answers the same routes under /api/<kind>: songs, artists, albums, genres,
//playlists, users, settings and api-keys

//A stretch of the rows of a kind, searched, filtered, sorted and cut by cursor by the backend. parameters: {search,
//filters, sort, direction, cursor, limit}, all optional, limit at most 500. Answers {items: [row with its relations],
//next_cursor, total}; next_cursor is null at the end
export function scrollRows(kind, parameters) {
    const body = {
        filter: {
            search: parameters.search,
            filters: parameters.filters,
            sort: parameters.sort,
            direction: parameters.direction
        },
        page: {
            cursor: parameters.cursor,
            limit: parameters.limit
        }
    };
    return callApi('QUERY', '/api/' + kind + '/list', body);
}

//The songs of a playlist in its order, a song can come twice. parameters: {id, cursor, limit}; answers like scrollRows
export function scrollPlaylistSongs(parameters) {
    return callApi('QUERY', '/api/playlists/songs', parameters);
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

//Every row of ids goes into the one of into: songs, artists, albums or genres. Answers that row as it is now
export function mergeRows(kind, into, ids) {
    return callApi('POST', '/api/' + kind + '/merge', { into: into, ids: ids });
}

//A page of the pairs of rows of a kind that look like the same one. page: {offset, limit}; answers {items: [{first,
//second}], total}
export function listDuplicates(kind, page) {
    return callApi('QUERY', '/api/' + kind + '/duplicates', { page: page });
}
