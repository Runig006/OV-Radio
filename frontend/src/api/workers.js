import { callApi } from './client.js';

//Every stage of the pipeline in order: [{name, queued, handling, failed, paused}]; then each change comes as
//worker.updated
export function getWorkers() {
    return callApi('GET', '/api/workers');
}

//It ends the batch it is on and takes no other until resumed; answers the worker
export function pauseWorker(name) {
    return callApi('POST', '/api/workers/' + encodeURIComponent(name) + '/pause');
}

export function resumeWorker(name) {
    return callApi('POST', '/api/workers/' + encodeURIComponent(name) + '/resume');
}
