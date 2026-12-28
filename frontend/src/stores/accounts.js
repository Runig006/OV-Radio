import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import { handleAppError } from '../errors.js';
import { listAccounts, listAccountTypes } from '../api/accounts.js';
import { useAuthStore } from './auth.js';
import { useWsStore } from './ws.js';

//The account types of the running modules and the accounts of the user (and of the server, for who manages the settings).
//The backend says only that they changed, and they are read again
export const useAccountsStore = defineStore('accounts', function () {
    const auth = useAuthStore();
    const ws = useWsStore();
    const types = ref([]);
    const own = ref([]);
    const server = ref([]);
    //False until the first read: a screen does not say "not connected" before it knows
    const isLoaded = ref(false);

    //An account of the user whose session is dead: the profile entry of the header warns of it
    const hasExpired = computed(function () {
        for (const account of own.value) {
            if (account.status === 'expired') {
                return true;
            }
        }
        return false;
    });

    async function load() {
        types.value = await listAccountTypes();
        own.value = await listAccounts('user');
        if (auth.can('settings.manage')) {
            server.value = await listAccounts('server');
        }
        isLoaded.value = true;
    }

    function onChange() {
        load().catch(handleAppError);
    }

    //How many screens follow them: the header always, the profile and the settings besides
    let followers = 0;

    //Reads them and follows the changes; stop() when the screen goes
    function start() {
        onChange();
        followers += 1;
        if (followers === 1) {
            ws.listen('accounts', onChange);
        }
    }

    function stop() {
        followers -= 1;
        if (followers === 0) {
            ws.unlisten('accounts', onChange);
        }
    }

    function reset() {
        types.value = [];
        own.value = [];
        server.value = [];
        isLoaded.value = false;
    }

    return { types, own, server, isLoaded, hasExpired, load, start, stop, reset };
});
