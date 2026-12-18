import { defineStore } from 'pinia';
import { ref } from 'vue';
import { listExternalKeys } from '../api/externalKeys.js';

//The external keys as the backend describes them, loaded once for every component that shows external ids
export const useExternalKeysStore = defineStore('externalKeys', function () {
    //null until loaded
    const keys = ref(null);
    //The request on its way, so two components asking at once make one request
    let pendingLoad = null;

    async function loadExternalKeys() {
        if (keys.value !== null) {
            return;
        }
        if (pendingLoad === null) {
            pendingLoad = fetchExternalKeys();
        }
        await pendingLoad;
    }

    async function fetchExternalKeys() {
        try {
            keys.value = await listExternalKeys();
        } finally {
            pendingLoad = null;
        }
    }

    function reset() {
        keys.value = null;
    }

    return {
        keys,
        loadExternalKeys,
        reset
    };
});
