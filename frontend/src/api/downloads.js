import { callApi } from './client.js';

//The forms of the sources the loaded download modules take: [{type, modules, fields}], modules being the names of the
//ones with that form and fields the definitions of the ref as ModuleSettingsForm draws them. A type is there once per
//form
export function getDownloadForms() {
    return callApi('QUERY', '/api/downloads/forms', {});
}

//Queues a download, answered with 202 {queued: true}, or {queued: false} when it was already in the queue. body: {type,
//ref, hint}, ref holding the fields of the form; hint only for a song of findSongs, as it came. A 422 (a ref no module
//can read) comes as an ApiError with the text of the backend in detail
export function addDownload(body) {
    return callApi('POST', '/api/downloads/add', body);
}
