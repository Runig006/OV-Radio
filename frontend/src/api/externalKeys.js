import { callApi } from './client.js';

//Every external key the backend knows, in display order: [{name, icon, key_types: {<key_type>: {entities, fields,
//url}}}]; entities are the entity kinds (songs, albums, artists, genres); fields is a non-empty list of field names;
//url optional and may have {placeholders} for the fields; icon optional (font class). Each row of external_ids carries
//the url already filled in Each key also has module: the name of the module whose texts it uses (its labels are in the
//texts of the locales)
export function listExternalKeys() {
    return callApi('QUERY', '/api/external-keys/list', {});
}
