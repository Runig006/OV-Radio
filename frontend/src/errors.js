import { ApiError, UNAUTHORIZED_STATUS } from './api/client.js';
import { router } from './router.js';
import { useAuthStore } from './stores/auth.js';

//Vue sends here what a handler throws; the stores show their own errors, this only handles an expired session
export function handleAppError(error) {
    if (error instanceof ApiError && error.statusCode === UNAUTHORIZED_STATUS) {
        useAuthStore().forgetUser();
        router.push({ name: 'login' });
        return;
    }
    console.error(error);
}
