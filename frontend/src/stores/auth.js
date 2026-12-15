import { defineStore } from 'pinia';
import { ref } from 'vue';
import { getMe, login as postLogin, logout as postLogout, updateMe as patchMe } from '../api/auth.js';
import { UNAUTHORIZED_STATUS } from '../api/client.js';

export const useAuthStore = defineStore('auth', function () {
    //{id, name, permissions}, or null when nobody is logged in
    const user = ref(null);
    //False until /api/auth/me answers once: the router waits for it before choosing a page
    const isChecked = ref(false);

    async function loadUser() {
        try {
            user.value = await getMe();
        } catch (error) {
            user.value = null;
            if (error.statusCode !== UNAUTHORIZED_STATUS) {
                console.error(error);
            }
        } finally {
            isChecked.value = true;
        }
    }

    async function login(name, password) {
        user.value = await postLogin(name, password);
        isChecked.value = true;
    }

    async function logout() {
        await postLogout();
        user.value = null;
    }

    //Your own profile: the navbar and the permissions follow what the API keeps
    async function updateMe(data) {
        user.value = await patchMe(data);
    }

    //The admin area changed this user: a logged in user who is it gets the new name and permissions
    function replaceUser(updated) {
        if (user.value !== null && user.value.id === updated.id) {
            user.value = updated;
        }
    }

    function forgetUser() {
        user.value = null;
    }

    function can(permission) {
        return user.value !== null && user.value.permissions.includes(permission);
    }

    return {
        user,
        isChecked,
        loadUser,
        login,
        logout,
        updateMe,
        replaceUser,
        forgetUser,
        can
    };
});
