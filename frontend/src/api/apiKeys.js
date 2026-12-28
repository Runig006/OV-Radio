import { callApi } from './client.js';

//Makes a key on the server: answers {api_key, key}, the only time the key itself comes back
export function createApiKey(userId, name) {
    return callApi('POST', '/api/api-keys/create', { user_id: userId, name: name });
}

//The modules a key can open, for any user: [{name, is_running}], the installed ones that take API keys and whether each
//one runs now
export function getKeyModules() {
    return callApi('QUERY', '/api/api-keys/modules', {});
}
