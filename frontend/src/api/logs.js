import { callApi } from './client.js';

//[{name, module, size, modified_at}]; module is null for the file of the app
export function getLogFiles() {
    return callApi('QUERY', '/api/logs/files', {});
}

//{data: [{time, level, logger, message}], meta: {offset, limit, total}}, newest first
//parameters: {file, level, search, offset, limit}; an empty level or search is left out
export function getLogEntries(parameters) {
    const body = { file: parameters.file, offset: parameters.offset, limit: parameters.limit };
    if (parameters.level) {
        body.level = parameters.level;
    }
    if (parameters.search) {
        body.search = parameters.search;
    }
    return callApi('QUERY', '/api/logs/scroll', body);
}
