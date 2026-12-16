import { callApi } from './client.js';

//Every module the backend found: [{name, version, state, error, enabled, capabilities: [{kind, name}], settings: [definition],
//translations: {lang: {key: text}}, problems_24h: {warnings, errors}}]; a definition is {key, type, default, secret, minimum, maximum, choices}
//with its full key (modules.<name>.<key>); state is loaded, error or unsupported
export function getModules() {
    return callApi('QUERY', '/api/modules/list', {});
}

//The settings of the system itself: {settings: [definition], translations: {lang: {key: text}}}
export function getCoreSettings() {
    return callApi('QUERY', '/api/modules/core', {});
}
