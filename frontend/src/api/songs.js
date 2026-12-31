import { buildQuery, callApi } from './client.js';

//The songs are read and saved with api/crud.js; these are the routes they have of their own

//Sends the songs to the metadata modules again: 202 {queued: n} modules are the names of the metadata modules that run;
//empty means all of them. A 422 when no metadata module is on or a name is not one of them
export function scrapeSongs(ids, modules) {
    return callApi('POST', '/api/songs/scrape', { ids: ids, modules: modules });
}

//Downloads the songs again: the modules are asked in their order and the first that can takes each song. 202 {queued,
//skipped}; skipped are the ones no module can download and the ones already waiting
export function redownloadSongs(ids) {
    return callApi('POST', '/api/songs/redownload', { ids: ids });
}

//Deletes the songs for good, the ones in the trash too: their rows, external ids and files are gone and a sync can
//bring them back. 204. The songs api/crud.js deletes go to the trash
export function deleteSongsForGood(ids) {
    return callApi('DELETE', '/api/songs/delete', { ids: ids, trash: false });
}

//Brings songs of the trash back: the ones a running module can download are asked for again and leave the trash, the
//others stay in it. Answers {restored: [ids], not_downloadable: [ids]}; a 422 when one is not in the trash
export function restoreSongs(ids) {
    return callApi('POST', '/api/songs/restore', { ids: ids });
}

//Searches one song by hand in every module that finds songs: [{module, candidates, error}], one per module, the one
//with more weight first; error is the text of its failure, null when it searched. candidates are [{provider, key_type,
//external_id, url, title, artists, album, year, duration, note}] best first. query is {title, artist_ids, artist,
//album_id, album}; all empty is the automatic search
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

//Searches a song the user wants by hand: {library, results}. library are the songs of the library [{id, title, variant,
//artists, album, duration, file_status}]; results one per module that finds songs, the one with more weight first, each
//{module, songs} or {module, error}. songs are [{title, variant, artists, album, duration, source, hint, song_id,
//deleted}]: source {type, ref} and hint go to addDownload as they are; song_id is the song of the library that has it,
//null when none, and deleted is true when that one is in the trash. duration is in seconds or null
export function findSongs(title, artists, duration) {
    return callApi('QUERY', '/api/songs/found', { title: title, artists: artists, duration: duration });
}

//The same search of a ghost song, as listGhostSongs gave it: the hint of each found song is then the ghost with the
//file of that one, so the download is named as the ghost
export function findGhostSong(ghost) {
    return callApi('QUERY', '/api/songs/found', { hint: ghost });
}

//The URL of the file of the song, streamed by the backend with ranges: for an audio element or the waveform
export function songFileUrl(id) {
    return '/api/songs/' + id + '/file';
}

//Prepares the download of the songs a list filter ({search, filters, sort, direction}) matches, only the ones with their
//file in the catalog: {ticket, total}. The ticket keeps the filter, not the songs; a 422 when none matches
export function prepareSongsDownload(filter) {
    return callApi('QUERY', '/api/songs/download/prepare', { filter: filter });
}

//The URL that downloads what a ticket of prepareSongsDownload says, to go to: one song is its file, more a zip with all
//of them, in the order of the filter. The ticket lasts two minutes and can be used again until then; a 404 after it
export function songsDownloadUrl(ticket) {
    return '/api/songs/download?' + buildQuery({ ticket: ticket });
}

//Only the audio from startMs to endMs stays in the file of the song; the old file is gone. 204, a 422 when the song has
//no placed file or the cut has no audio
export function cutSongFile(id, startMs, endMs) {
    return callApi('POST', '/api/songs/cut', { id: id, start_ms: startMs, end_ms: endMs });
}

//The candidate the user chose, as findSongCandidates answered it: the module writes it into the song and meta looks at
//it again. 202 {queued}
export function pickSongCandidate(id, module, candidate) {
    const body = {
        id: id,
        module: module,
        candidate: candidate
    };
    return callApi('POST', '/api/songs/pick', body);
}

//Writes again the file of every song in the catalog with its tags, its cover and its path: 202 {queued: n}.
//The songs change one by one, as the ws says
export function retagSongs() {
    return callApi('POST', '/api/songs/retag', {});
}
