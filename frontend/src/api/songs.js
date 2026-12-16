import { callApi } from './client.js';

//The songs are read and saved with api/crud.js; this is the only route they have of their own

//Sends the songs to the metadata modules again: 202 {queued: n}; a 422 when there is no such module
export function scrapeSongs(ids) {
    return callApi('POST', '/api/songs/scrape', { ids: ids });
}
