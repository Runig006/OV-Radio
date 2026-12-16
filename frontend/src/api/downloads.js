import { callApi } from './client.js';

//The types of source the loaded download modules handle: [{type, module}]
export function getDownloadTypes() {
    return callApi('QUERY', '/api/downloads/types', {});
}

//Queues a download, answered with 202 {queued: true}. body: {type, ref}, ref being the object the module of the type reads
//({url} for a link given as text); a 422 comes as an ApiError with the text of the backend in detail
export function addDownload(body) {
    return callApi('POST', '/api/downloads/add', body);
}
