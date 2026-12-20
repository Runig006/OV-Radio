import { ApiError, UNAUTHORIZED_STATUS } from './api/client.js';
import { router } from './router.js';
import { useAuthStore } from './stores/auth.js';
import { useToastStore } from './stores/toasts.js';
import { resetLibrary } from './stores/library.js';

//The session is gone: nobody is logged in any more and what was loaded for them goes
export function handleUnauthorized() {
    useAuthStore().forgetUser();
    resetLibrary();
    if (router.currentRoute.value.name !== 'login') {
        router.push({ name: 'login' });
    }
}

//Vue sends here what a handler throws: an expired session goes to the login, a failed call to a toast
export function handleAppError(error) {
    if (error instanceof ApiError && error.statusCode === UNAUTHORIZED_STATUS) {
        handleUnauthorized();
        return;
    }
    if (error instanceof ApiError) {
        useToastStore().showError(error);
        return;
    }
    console.error(error);
}
