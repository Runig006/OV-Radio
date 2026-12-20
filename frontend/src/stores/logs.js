import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import { getLogEntries, getLogFiles } from '../api/logs.js';
import { useToastStore } from './toasts.js';

//Entries asked for on every stretch
const STRETCH_SIZE = 100;
//The file the page opens on
const CURRENT_FILE = 'ov-radio.log';
const LEVELS = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'];

//The log files of the API, one at a time, newest entry first; the entries are read from the end of the file backwards
export const useLogsStore = defineStore('logs', function () {
    const files = ref([]);
    const entries = ref([]);
    //The byte the next stretch is read before; null at the start of the file
    const cursor = ref(null);
    //Until the first stretch came there is something to load
    const hasFirstStretch = ref(false);
    const isLoading = ref(false);
    const error = ref(null);
    const filters = ref({
        file: CURRENT_FILE,
        level: 'INFO',
        search: ''
    });
    let requestNumber = 0;
    let rowCount = 0;

    const hasMore = computed(function () {
        return !hasFirstStretch.value || cursor.value !== null;
    });

    async function loadFiles() {
        try {
            files.value = await getLogFiles();
        } catch (requestError) {
            error.value = requestError;
            useToastStore().showError(requestError);
        }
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
                cursor: cursor.value,
                limit: STRETCH_SIZE
            });
            if (number !== requestNumber) {
                return;
            }
            appendEntries(stretch.items);
            cursor.value = stretch.next_cursor;
            hasFirstStretch.value = true;
        } catch (requestError) {
            if (number === requestNumber) {
                error.value = requestError;
                useToastStore().showError(requestError);
            }
        } finally {
            if (number === requestNumber) {
                isLoading.value = false;
            }
        }
    }

    function appendEntries(items) {
        for (const item of items) {
            rowCount += 1;
            entries.value.push({ ...item, rowId: rowCount });
        }
    }

    function setFilters(changes) {
        Object.assign(filters.value, changes);
        reset();
        return loadMore();
    }

    function reset() {
        requestNumber += 1;
        entries.value = [];
        cursor.value = null;
        hasFirstStretch.value = false;
        isLoading.value = false;
        error.value = null;
    }

    return {
        files,
        entries,
        cursor,
        hasFirstStretch,
        isLoading,
        error,
        filters,
        hasMore,
        levels: LEVELS,
        loadFiles,
        loadMore,
        setFilters,
        reset
    };
});
