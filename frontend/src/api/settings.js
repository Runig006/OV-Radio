import { callApi } from './client.js';

//Every setting with its definition: [{key, type, value, default, minimum, maximum}]
export function getSettings() {
    return callApi('GET', '/api/settings');
}

//Only the ones that change, by key: {'workers.downloads.parallel': 2}; answers the whole list again
export function updateSettings(values) {
    return callApi('PUT', '/api/settings', { values: values });
}
