import { ApiError, UNAUTHORIZED_STATUS } from './api/client.js';
import { router } from './router.js';
import { useAuthStore } from './stores/auth.js';
import { resetLibrary } from './stores/library.js';

//The session is gone: nobody is logged in any more and what was loaded for them goes
export function handleUnauthorized() {
    useAuthStore().forgetUser();
    resetLibrary();
    if (router.currentRoute.value.name !== 'login') {
        router.push({ name: 'login' });
    }
}

//Vue sends here what a handler throws; the stores show their own errors, this only handles an expired session
export function handleAppError(error) {
    if (error instanceof ApiError && error.statusCode === UNAUTHORIZED_STATUS) {
        handleUnauthorized();
        return;
    }
    console.error(error);
}
