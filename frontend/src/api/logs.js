import { buildQuery, callApi } from './client.js';

//[{name, size, modified_at}], today's first
export function getLogFiles() {
    return callApi('GET', '/api/logs/files');
}

//{data: [{time, level, logger, message}], meta: {offset, limit, total}}, newest first
export function getLogEntries(parameters) {
    return callApi('GET', '/api/logs?' + buildQuery(parameters));
}
