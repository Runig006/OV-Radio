import { callApi } from './client.js';

//What every worker does:
//{workers: [{name, parallel_works, is_paused, running, queued, queued_total, scheduled, scheduled_total}]}; is_paused
//tells whether the worker starts nothing. A work is
//{id, type, modules, playlist_id, playlist_name, source: {type, ref} | null, song_count, attempts, last_error, run_at,
//started_at, last_line: {level, text} | null}, type being sync_source, download, meta or redownload; last_line is the last line a
//running work wrote to the log. A meta work is a normal database work: modules are the names of the meta modules it
//runs, empty means every enabled one. queued are the due works that wait for a slot, scheduled the ones due later;
//each list holds the next ones only, its total counts them all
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

//A pass of the cleaner now, in the background; answers {started}, false while one runs
export function runCleaner() {
    return callApi('POST', '/api/works/cleaner', {});
}
