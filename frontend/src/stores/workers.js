import { defineStore } from 'pinia';
import { ref } from 'vue';
import { listEntities } from '../api/library.js';
import { retrySongs } from '../api/songs.js';
import { getWorkers, pauseWorker, resumeWorker } from '../api/workers.js';

//The most ids the retry and the song list take at once
const RETRY_STRETCH = 500;

//The jobs page: each stage of the pipeline, as the server has it now; then the worker.updated of the events socket
export const useWorkersStore = defineStore('workers', function () {
    //{name: worker}; empty until loaded
    const workersByName = ref({});
    //The names in pipeline order, as the API gave them
    const names = ref([]);
    const isLoaded = ref(false);

    async function loadWorkers() {
        const workers = await getWorkers();
        const byName = {};
        const order = [];
        for (const worker of workers) {
            byName[worker.name] = worker;
            order.push(worker.name);
        }
        workersByName.value = byName;
        names.value = order;
        isLoaded.value = true;
    }

    //A worker.updated of the events socket
    function applyUpdate(worker) {
        workersByName.value[worker.name] = worker;
    }

    //Paused or resumed; the answer is the worker as it is now, and worker.updated brings it to the other sessions
    async function setPaused(name, paused) {
        const worker = paused ? await pauseWorker(name) : await resumeWorker(name);
        applyUpdate(worker);
    }

    //Every song of a failed status back to its stage, a stretch at a time; bounded by the total at the start, so one
    //that fails again meanwhile waits for the next click
    async function retryFailed(status) {
        let retried = 0;
        let total = null;
        while (total === null || retried < total) {
            const stretch = await listEntities('songs', {
                statuses: [status],
                offset: 0,
                limit: RETRY_STRETCH
            });
            if (total === null) {
                total = stretch.meta.total;
            }
            if (stretch.data.length === 0) {
                return;
            }
            const ids = [];
            for (const song of stretch.data) {
                ids.push(song.id);
            }
            await retrySongs(ids);
            retried += ids.length;
        }
    }

    function reset() {
        workersByName.value = {};
        names.value = [];
        isLoaded.value = false;
    }

    return {
        workersByName,
        names,
        isLoaded,
        loadWorkers,
        applyUpdate,
        setPaused,
        retryFailed,
        reset
    };
});
