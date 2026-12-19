import { callApi } from './client.js';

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
