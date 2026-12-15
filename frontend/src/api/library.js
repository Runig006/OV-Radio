import { callApi } from './client.js';

//Songs, artists, albums, genres and playlists answer the same way: the list, narrowed by its filters and by ids among
//them, gives {data, meta: {offset, limit, total}}; the detail of one is that list narrowed to it.
//The list is a QUERY (RFC 10008): a GET with the filters in the body
export function listEntities(kind, parameters) {
    return callApi('QUERY', '/api/' + kind, withoutEmpty(parameters));
}

export function getEntity(kind, id) {
    return callApi('GET', '/api/' + kind + '/' + id);
}

//The lead of the Wikipedia article of an artist, an album or a genre, asked when it is shown
export function getDescription(kind, id) {
    return callApi('GET', '/api/' + kind + '/' + id + '/description');
}

//A new artist or album from a MusicBrainz link or id; the API answers {created, item}, created false when it was there already
export function createFromMusicBrainz(kind, reference) {
    return callApi('POST', '/api/' + kind, { reference: reference });
}

//The counts of the artists, albums and genres with no song, which the cleanup deletes
export function getUnused() {
    return callApi('GET', '/api/library/unused');
}

//Deletes what getUnused counts; the answer has the counts of what was deleted
export function deleteUnused() {
    return callApi('DELETE', '/api/library/unused');
}

//Artists with only the fields that change, each with its id: the answer is the list of the updated artists
export function updateArtists(artists) {
    return callApi('PATCH', '/api/artists', { artists: artists });
}

//Albums with only the fields that change, each with its id: the answer is the list of the updated albums
export function updateAlbums(albums) {
    return callApi('PATCH', '/api/albums', { albums: albums });
}

//Genres with only the fields that change, each with its id: the answer is the list of the updated genres
export function updateGenres(genres) {
    return callApi('PATCH', '/api/genres', { genres: genres });
}

//The songs of the ids given move to the one kept, and those ids are deleted; the answer is the kept item
export function mergeEntities(kind, into, ids) {
    return callApi('POST', '/api/' + kind + '/merge', { into: into, ids: ids });
}

//The new picture of an artist, as a file: the answer is the artist with its new image
export function uploadArtistImage(id, file) {
    const form = new FormData();
    form.append('file', file);
    return callApi('PUT', '/api/artists/' + id + '/image', form);
}

//The new cover of an album, as a file: the answer is the album with its new image
export function uploadAlbumCover(id, file) {
    const form = new FormData();
    form.append('file', file);
    return callApi('PUT', '/api/albums/' + id + '/cover', form);
}

//An empty search is no search
function withoutEmpty(parameters) {
    const body = {};
    for (const [name, value] of Object.entries(parameters)) {
        if (value !== null && value !== undefined && value !== '') {
            body[name] = value;
        }
    }
    return body;
}
