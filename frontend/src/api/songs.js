import { buildQuery, callApi } from './client.js';

//The songs are read and saved with api/crud.js; these are the routes they have of their own

//Sends the songs to the metadata modules again: 202 {queued: n}
//modules are the names of the metadata modules that run; empty means all of them. A 422 when no metadata module is on or a name is not one of them
export function scrapeSongs(ids, modules) {
    return callApi('POST', '/api/songs/scrape', { ids: ids, modules: modules });
}

//The running modules that can download at least one of the songs again: [{module, count}], count being how many of them
export function listSongDownloads(ids) {
    return callApi('QUERY', '/api/songs/downloads', { ids: ids });
}

//Downloads the songs again with the module: 202 {queued, skipped}; skipped are the ones it cannot download and the ones
//already waiting
export function redownloadSongs(ids, module) {
    return callApi('POST', '/api/songs/redownload', { ids: ids, module: module });
}

//Searches one song by hand in every module that finds songs: [{module, candidates, error}], one per module, the one
//with more weight first; error is the text of its failure, null when it searched. candidates are [{provider,
//key_type, external_id, url, title, artists, album, year, duration, note}] best first. query is {title, artist_ids, artist, album_id, album};
//all empty is the automatic search
export function findSongCandidates(id, query) {
    return callApi('QUERY', '/api/songs/candidates', {
        id: id,
        title: query.title,
        artist_ids: query.artist_ids,
        artist: query.artist,
        album_id: query.album_id,
        album: query.album
    });
}

//The URL of the file of the song, streamed by the backend with ranges: for an audio element or the waveform
export function songFileUrl(id) {
    return '/api/songs/' + id + '/file';
}

//The URL that downloads the files of the songs, for a link: one song is its file, more a zip with all of them. Only songs
//in the catalog; a 422 when one has no file there
export function songsDownloadUrl(ids) {
    return '/api/songs/download?' + buildQuery({ ids: ids });
}

//Only the audio from startMs to endMs stays in the file of the song; the old file is gone. 204, a 422 when the song has no
//placed file or the cut has no audio
export function cutSongFile(id, startMs, endMs) {
    return callApi('POST', '/api/songs/cut', { id: id, start_ms: startMs, end_ms: endMs });
}

//The candidate the user chose: the module writes it into the song and meta looks at it again. 202 {queued}
export function pickSongCandidate(id, module, provider, keyType, externalId) {
    const body = {
        id: id,
        module: module,
        provider: provider,
        key_type: keyType,
        external_id: externalId
    };
    return callApi('POST', '/api/songs/pick', body);
}

//Writes again the file of every song in the catalog with its tags, its cover and its path: 202 {queued: n}.
//The songs change one by one, as the ws says
export function retagSongs() {
    return callApi('POST', '/api/songs/retag', {});
}
