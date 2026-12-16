import { callApi } from './client.js';

//What every worker does: {workers: [{name, parallel_works, running, waiting, waiting_total}]}; a work is
//{id, type, playlist_id, playlist_name, source: {type, ref} | null, song_count, attempts, last_error, run_at, started_at},
//type being sync_source, download or meta. waiting holds the next ones only, waiting_total counts them all
export function getWorkerStatus() {
    return callApi('QUERY', '/api/works/status', {});
}
