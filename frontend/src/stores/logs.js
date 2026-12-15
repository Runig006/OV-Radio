import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import { getLogEntries, getLogFiles } from '../api/logs.js';

//Lines asked for on every scroll stretch
const STRETCH_SIZE = 200;
//Today's file: the only one log.created adds to
const CURRENT_FILE = 'ov-radio.log';
const LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'];

//The log files of the API, one at a time, newest line first; live lines come from the events socket
export const useLogsStore = defineStore('logs', function () {
    const files = ref([]);
    const entries = ref([]);
    //null until the first stretch answers
    const total = ref(null);
    const isLoading = ref(false);
    const error = ref(null);
    const filters = ref({
        file: CURRENT_FILE,
        level: 'INFO',
        search: ''
    });
    //False while nobody looks at the logs: live lines are not kept then
    const isOpen = ref(false);
    let requestNumber = 0;

    const hasMore = computed(function () {
        return total.value === null || entries.value.length < total.value;
    });

    async function loadFiles() {
        files.value = await getLogFiles();
    }

    async function loadMore() {
        if (isLoading.value || !hasMore.value) {
            return;
        }
        const number = requestNumber;
        isLoading.value = true;
        error.value = null;
        try {
            const stretch = await getLogEntries({
                ...filters.value,
                offset: entries.value.length,
                limit: STRETCH_SIZE
            });
            if (number !== requestNumber) {
                return;
            }
            entries.value = entries.value.concat(stretch.data);
            total.value = stretch.meta.total;
        } catch (requestError) {
            if (number === requestNumber) {
                error.value = requestError;
            }
            throw requestError;
        } finally {
            if (number === requestNumber) {
                isLoading.value = false;
            }
        }
    }

    function setFilters(changes) {
        Object.assign(filters.value, changes);
        reset();
        return loadMore();
    }

    //log.created of the events socket: on top when it would show with the filters in use
    function addLive(entry) {
        if (!isOpen.value || total.value === null || filters.value.file !== CURRENT_FILE) {
            return;
        }
        if (LEVELS.indexOf(entry.level) < LEVELS.indexOf(filters.value.level)) {
            return;
        }
        const search = filters.value.search.trim().toLowerCase();
        const text = (entry.message + ' ' + entry.logger).toLowerCase();
        if (search !== '' && !text.includes(search)) {
            return;
        }
        entries.value = [entry].concat(entries.value);
        total.value += 1;
    }

    function reset() {
        requestNumber += 1;
        entries.value = [];
        total.value = null;
        isLoading.value = false;
        error.value = null;
    }

    return {
        files,
        entries,
        total,
        isLoading,
        error,
        filters,
        isOpen,
        hasMore,
        levels: LEVELS,
        loadFiles,
        loadMore,
        setFilters,
        addLive,
        reset
    };
});
