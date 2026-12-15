import { callApi } from './client.js';

//Links or ids of any service, one per line of the Add page: saved for the add worker, one addition per line in order
export function addSongs(references) {
    return callApi('POST', '/api/songs', { references: references });
}

//Audio files or ZIPs with them: one result per file, in order
export function uploadSongFiles(files) {
    const form = new FormData();
    for (const file of files) {
        form.append('files', file);
    }
    return callApi('POST', '/api/songs/files', form);
}

//Failed songs back to the stage that broke: the downloader or the tagger; they come back as song.updated
export function retrySongs(ids) {
    return callApi('POST', '/api/songs/retry', {
        ids: ids
    });
}

//Temporary songs kept for good: they come back in the shape of the store rows
export function keepSongs(ids) {
    return callApi('POST', '/api/songs/keep', {
        ids: ids
    });
}

//Songs with only the fields that change, each with its id: the saved songs come back in the same shape as the store rows
export function updateSongs(songs) {
    return callApi('PATCH', '/api/songs', {
        songs: songs
    });
}

//Songs to the trash: 204, and the song.deleted event takes them out of every list
export function deleteSongs(ids) {
    return callApi('DELETE', '/api/songs', {
        ids: ids
    });
}
