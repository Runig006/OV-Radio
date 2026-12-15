import { callApi } from './client.js';

//Every module with its state: [{name, kind, state, error, enabled}]; enabled is the saved switch, which a restart applies
export function getModules() {
    return callApi('GET', '/api/modules');
}

//Saves the switch of a module; answers the module. It is not started or stopped now
export function updateModule(name, enabled) {
    return callApi('PUT', '/api/modules/' + encodeURIComponent(name), { enabled: enabled });
}
