import { callApi } from './client.js';

//What every worker does: {workers: [{name, parallel_works, is_paused, running, waiting, waiting_total}]}; is_paused
//tells whether the worker starts nothing. A work is
//{id, type, modules, playlist_id, playlist_name, source: {type, ref} | null, song_count, attempts, last_error, run_at, started_at},
//type being sync_source, download or meta. A meta work is a normal database work: modules are the names of the meta
//modules it runs, empty means every enabled one. waiting holds the next ones only, waiting_total counts them all
export function getWorkerStatus() {
    return callApi('QUERY', '/api/works/status', {});
}

//Pauses or resumes a worker by its name ('download' or 'meta'); answers {name, is_paused}
export function pauseWorker(name, isPaused) {
    const body = {
        worker: name,
        is_paused: isPaused
    };
    return callApi('POST', '/api/works/pause', body);
}
