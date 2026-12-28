import { callApi } from './client.js';

//Every external key the backend knows, in display order: [{name, icon, module, key_types: {<key_type>: {entities,
//fields, url, module}}}]; entities are the entity kinds (songs, albums, artists, genres); fields is a non-empty list of
//field names; url optional and may have {placeholders} for the fields; icon optional (font class). Each row of
//external_ids carries the url already filled in. The module of a key is the one whose texts name the provider; the
//module of a key type, the one that declares it, whose texts label it and its fields
export function listExternalKeys() {
    return callApi('QUERY', '/api/external-keys/list', {});
}
