import { callApi } from './client.js';

//The API keys of the logged in user, by name: [{id, name, created_at}]
export function getApiKeys() {
    return callApi('GET', '/api/auth/me/api-keys');
}

//The key itself comes back only here: {api_key: {id, name, created_at}, key}
export function createApiKey(name) {
    return callApi('POST', '/api/auth/me/api-keys', { name: name });
}

export function deleteApiKey(keyId) {
    return callApi('DELETE', '/api/auth/me/api-keys/' + keyId);
}
