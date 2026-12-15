import { callApi } from './client.js';

//The types a playlist source can have, one per downloader of the API: ['youtube']
export function getSourceTypes() {
    return callApi('GET', '/api/sources/types');
}
