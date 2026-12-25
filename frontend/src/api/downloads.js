import { callApi } from './client.js';

//The types the loaded download modules handle: [{type, module, is_single, fields}], fields being the definitions of the
//ref as ModuleSettingsForm draws them. is_single true is a download on its own (a local file), not a source to sync
export function getDownloadTypes() {
    return callApi('QUERY', '/api/downloads/types', {});
}

//Queues a download, answered with 202 {queued: true}, or {queued: false} when it was already in the queue. body: {type,
//ref, hint}, ref holding the fields of the type; hint only for a song of findSongs, as it came. A 422 (a ref the module
//cannot read) comes as an ApiError with the text of the backend in detail
export function addDownload(body) {
    return callApi('POST', '/api/downloads/add', body);
}
