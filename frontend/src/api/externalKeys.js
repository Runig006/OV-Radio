import { callApi } from './client.js';

//Every external key the backend knows, in display order: [{name, groups, url, icon}]; groups are the parts of the external
//id, url the address with {group} to fill and icon the font class of the service; url and icon may be null
export function listExternalKeys() {
    return callApi('QUERY', '/api/external-keys/list', {});
}
