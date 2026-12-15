import { defineStore } from 'pinia';
import { ref } from 'vue';
import { createUser, deleteUser as removeUser, getUser, getUsers, updateUser } from '../api/users.js';
import { useAuthStore } from './auth.js';

export const useUsersStore = defineStore('users', function () {
    //{id: user} with {id, name, permissions}; empty until the list is loaded
    const usersById = ref({});
    //False until the list is loaded: the page waits for it before it says there are no users
    const isLoaded = ref(false);

    async function loadUsers() {
        const users = await getUsers();
        const byId = {};
        for (const user of users) {
            byId[user.id] = user;
        }
        usersById.value = byId;
        isLoaded.value = true;
    }

    async function loadUser(userId) {
        putUser(await getUser(userId));
    }

    //userId null creates it
    async function saveUser(userId, data) {
        const user = userId === null ? await createUser(data) : await updateUser(userId, data);
        putUser(user);
        useAuthStore().replaceUser(user);
        return user;
    }

    async function deleteUser(userId) {
        await removeUser(userId);
        delete usersById.value[userId];
    }

    function putUser(user) {
        usersById.value[user.id] = user;
    }

    function reset() {
        usersById.value = {};
        isLoaded.value = false;
    }

    return {
        usersById,
        isLoaded,
        loadUsers,
        loadUser,
        saveUser,
        deleteUser,
        reset
    };
});
