import { callApi } from './client.js';

//The songs are read and saved with api/crud.js; this is the only route they have of their own

//Sends the songs to the metadata modules again: 202 {queued: n}
//modules are the names of the metadata modules that run; empty means all of them. A 422 when no metadata module is on or a name is not one of them
export function scrapeSongs(ids, modules) {
    return callApi('POST', '/api/songs/scrape', { ids: ids, modules: modules });
}
