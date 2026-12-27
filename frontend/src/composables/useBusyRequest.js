import { ref } from 'vue';
import { useToastStore } from '../stores/toasts.js';

//A request that keeps its key busy while it runs: a failure goes to a toast. run answers whether it went well, so the
//caller does what comes after only then
export function useBusyRequest() {
    const toasts = useToastStore();
    const isBusy = ref(false);

    async function run(request) {
        isBusy.value = true;
        try {
            await request();
            return true;
        } catch (error) {
            toasts.showError(error);
            return false;
        } finally {
            isBusy.value = false;
        }
    }

    return {
        isBusy,
        run
    };
}

//The same for a list of things, each with its own key: one row of a list waits while the others go on
export function useBusyKeys() {
    const toasts = useToastStore();
    const busyKeys = ref([]);

    function isBusy(key) {
        return busyKeys.value.includes(key);
    }

    async function run(key, request) {
        busyKeys.value = [...busyKeys.value, key];
        try {
            await request();
            return true;
        } catch (error) {
            toasts.showError(error);
            return false;
        } finally {
            busyKeys.value = busyKeys.value.filter(function (busyKey) {
                return busyKey !== key;
            });
        }
    }

    return {
        isBusy,
        run
    };
}
