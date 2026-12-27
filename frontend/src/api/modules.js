import { callApi } from './client.js';

//Every module the backend found: [{name, version, state, is_enabled, error, capabilities, source_types}]; capabilities
//holds 'download_source', 'add_meta', 'identify_song', 'find_song', 'suggest' and 'list_discography', source_types the
//types of source it downloads; state is loaded, off or error
export function getModules() {
    return callApi('QUERY', '/api/modules/list', {});
}

//The texts of the modules, for every locale: {<locale>: {<module name>: {module_name, intro, settings, refs,
//externalKeys}}}; every part is optional
export function getModuleTexts() {
    return callApi('QUERY', '/api/modules/texts', {});
}

//Switches a module on or off at once; answers the module as the list gives it
export function saveModuleSwitch(name, isEnabled) {
    return callApi('POST', '/api/modules/switch', { name: name, is_enabled: isEnabled });
}
