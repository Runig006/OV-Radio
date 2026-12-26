import { callApi } from './client.js';

//The ghosts of the library: the songs of an album of the library the modules that know discographies know and the
//library does not have. Answers {results}, one per module, each {module, songs} or {module, error}; songs are hints
//[{title, variant, artists, album, duration, release_date, isrc, external_ids, md5}] in the order of the album, for
//findGhostSong as they are. A 422 when no module knows discographies
export function listGhostSongs(albumId) {
    return callApi('QUERY', '/api/albums/ghosts', { id: albumId });
}

//The albums of an artist of the library the modules know and the library does not have, the newest first: {results},
//one per module, each {module, albums} or {module, error}; albums are [{title, artists, year, external_ids}], and the
//one the user opens is saved as an album of the library
export function listGhostAlbums(artistId) {
    return callApi('QUERY', '/api/artists/ghosts', { id: artistId });
}
