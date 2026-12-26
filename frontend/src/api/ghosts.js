import { callApi } from './client.js';

//The ghosts of the library: the songs of an album the modules that know discographies know and the library does not
//have. albumId is an album of the library, or null with album, one of listGhostAlbums as it came. Answers {results}, one
//per module, each {module, songs} or {module, error}; songs are hints [{title, variant, artists, album, duration,
//release_date, isrc, external_ids, md5}] in the order of the album, for findGhostSong as they are. A 422 when no module
//knows discographies
export function listGhostSongs(albumId, album) {
    if (albumId !== null) {
        return callApi('QUERY', '/api/albums/ghosts', { id: albumId });
    }
    return callApi('QUERY', '/api/albums/ghosts', { album: album });
}

//The albums of an artist of the library the modules know and the library does not have, the newest first: {results},
//one per module, each {module, albums} or {module, error}; albums are [{title, artists, year, external_ids}]
export function listGhostAlbums(artistId) {
    return callApi('QUERY', '/api/artists/ghosts', { id: artistId });
}
