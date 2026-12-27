import { callApi } from './client.js';

//[{name, module, size, modified_at}]; module is null for the file of the app
export function getLogFiles() {
    return callApi('QUERY', '/api/logs/files', {});
}

//{items: [{time, level, logger, message}], next_cursor}, newest first; next_cursor is the byte to ask from next, null
//at the start of the file parameters: {file, level, search, cursor, limit}; an empty level or search is left out, a
//null cursor starts from the end
export function getLogEntries(parameters) {
    const body = {
        file: parameters.file,
        cursor: parameters.cursor,
        limit: parameters.limit
    };
    if (parameters.level) {
        body.level = parameters.level;
    }
    if (parameters.search) {
        body.search = parameters.search;
    }
    return callApi('QUERY', '/api/logs/scroll', body);
}
