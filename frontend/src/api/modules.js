import { callApi } from './client.js';

//Every module the backend found: [{name, version, state, is_enabled, error, capabilities, source_types}]; capabilities
//holds 'download', 'meta' and 'find', source_types the types of source it downloads; state is loaded, off or error
export function getModules() {
    return callApi('QUERY', '/api/modules/list', {});
}

//Switches a module on or off at once; answers the module as the list gives it
export function saveModuleSwitch(name, isEnabled) {
    return callApi('POST', '/api/modules/switch', { name: name, is_enabled: isEnabled });
}
