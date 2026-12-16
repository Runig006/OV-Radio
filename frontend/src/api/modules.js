import { callApi } from './client.js';

//Every module the backend found: [{name, version, state, error, capabilities, source_types}]; capabilities holds 'download'
//and 'meta', source_types the types of source it downloads; state is loaded or error
export function getModules() {
    return callApi('QUERY', '/api/modules/list', {});
}
