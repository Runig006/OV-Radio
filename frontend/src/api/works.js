import { callApi } from './client.js';

//What every worker does:
//{workers: [{name, parallel_works, is_paused, running, queued, queued_total, scheduled, scheduled_total, waiting,
//waiting_total, blocks}]};
//is_paused tells whether the worker starts nothing; blocks are the modules whose service refuses everything for now
//([] for the workers that do not download). A work is
//{id, type, parent_id, modules, playlist_id, playlist_name, radio_id, radio_name, source: {type, ref} | null, song_count,
//attempts, last_error, run_at, started_at, last_line: {level, text} | null}, type being import (a download and its meta),
//sync_source, radio_source, download, song_download, meta, add_discover (run by the worker 'discover'), suggest or find_song;
//parent_id is the work that waits for it, null for one asked for on its own; last_line is the last line a
//running work wrote to the log. A meta work is a normal database work: modules are the names of the meta modules it
//runs, empty means every enabled one. queued are the due works that wait for a slot, scheduled the ones due later and
//waiting the parents that wait for their children, with a null run_at; each list holds the next ones only, its total
//counts them all
export function getWorkerStatus() {
    return callApi('QUERY', '/api/works/status', {});
}

//Pauses or resumes a worker by its name ('download', 'meta', 'suggest' or 'find'); answers {name, is_paused}
export function pauseWorker(name, isPaused) {
    const body = {
        worker: name,
        is_paused: isPaused
    };
    return callApi('POST', '/api/works/pause', body);
}

//Takes away the block of an account of a module that refuses everything its works ask (blocks of the status: [{module,
//account_id, account_owner, error, blocked_until, is_probing, waiting_work_ids}], blocked_until in UTC; account_id is null for
//the calls without account, account_owner the name of the user of the account, null for the one of the server); its next
//download tests it at once. Answers {module, account_id}
export function unblockModule(name, accountId) {
    const body = {
        module: name,
        account_id: accountId
    };
    return callApi('POST', '/api/works/unblock', body);
}

//A pass of the cleaner now, in the background; answers {started}, false while one runs
export function runCleaner() {
    return callApi('POST', '/api/works/cleaner', {});
}
