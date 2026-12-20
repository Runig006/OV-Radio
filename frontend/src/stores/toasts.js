import { defineStore } from 'pinia';
import { ref } from 'vue';
import { ApiError, UNAUTHORIZED_STATUS } from '../api/client.js';
import { getApiErrorText } from '../errorTexts.js';

//Older toasts leave when a new one would pass this number
const MAX_TOASTS = 3;

//The floating notices at the foot of the page: what went well and what failed, said in one place. Each one leaves when
//its CSS animation ends (ToastStack), so there is no timer here
export const useToastStore = defineStore('toasts', function () {
    //{id, isSuccess, text}, oldest first
    const toasts = ref([]);
    let nextToastId = 1;

    //What failed: an ApiError says its status and detail, anything else its message. A 401 says nothing, the front is
    //already going to the login
    function showError(error) {
        if (error instanceof ApiError) {
            if (error.statusCode === UNAUTHORIZED_STATUS) {
                return;
            }
            addToast(false, getApiErrorText(error));
        } else {
            addToast(false, error.message);
        }
    }

    function showSuccess(text) {
        addToast(true, text);
    }

    function addToast(isSuccess, text) {
        toasts.value.push({ id: nextToastId, isSuccess: isSuccess, text: text });
        nextToastId += 1;
        if (toasts.value.length > MAX_TOASTS) {
            toasts.value.shift();
        }
    }

    function dismissToast(toastId) {
        toasts.value = toasts.value.filter(function (toast) {
            return toast.id !== toastId;
        });
    }

    return {
        toasts,
        showError,
        showSuccess,
        dismissToast
    };
});
