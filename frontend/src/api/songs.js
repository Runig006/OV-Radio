import { callApi } from './client.js';

//The songs are read and saved with api/crud.js; these are the routes they have of their own

//Sends the songs to the metadata modules again: 202 {queued: n}
//modules are the names of the metadata modules that run; empty means all of them. A 422 when no metadata module is on or a name is not one of them
export function scrapeSongs(ids, modules) {
    return callApi('POST', '/api/songs/scrape', { ids: ids, modules: modules });
}

//The ways the song can be downloaded again: [{module, provider, external_id}], one per running module and external id
export function listSongDownloads(id) {
    return callApi('QUERY', '/api/songs/downloads', { id: id });
}

//Downloads the song again with the module: 202 {queued}, false when the same one is already waiting
export function redownloadSong(id, module) {
    return callApi('POST', '/api/songs/redownload', { id: id, module: module });
}
