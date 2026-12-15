<template>
    <section class="users-view">
        <AppSheet
            :title="t('app.users.title')"
            icon="person"
            :note="users.isLoaded ? t('app.users.total', { total: sortedUsers.length }, sortedUsers.length) : null"
        >
            <div class="body">
                <p v-if="error !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ getApiErrorText(error) }}</span>
                </p>
                <p v-if="deleteError !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ deleteError }}</span>
                </p>
                <p v-else-if="users.isLoaded && sortedUsers.length === 0" class="notice">
                    <span class="lcd-tag dim">{{ t('app.form.nothing') }}</span>
                    <span>{{ t('app.users.empty') }}</span>
                </p>
                <ul v-else-if="users.isLoaded" class="spines">
                    <li
                        v-for="user in sortedUsers"
                        :key="user.id"
                        class="spine"
                        :class="'ov-shell-' + (user.id % 8)"
                    >
                        <span class="label">
                            <span class="title">{{ user.name }}</span>
                            <span class="sub">{{ getPermissionLabels(user) }}</span>
                        </span>
                        <RouterLink
                            :to="{ name: 'user-edit', params: { id: user.id } }"
                            class="btn btn-secondary btn-icon"
                            :title="t('app.users.edit')"
                            :aria-label="t('app.users.edit')"
                        >
                            <i class="fa-solid fa-pen" aria-hidden="true"></i>
                        </RouterLink>
                        <button
                            v-if="user.id !== auth.user.id"
                            type="button"
                            class="btn btn-danger btn-icon"
                            :title="t('app.users.delete')"
                            :aria-label="t('app.users.delete')"
                            @click="remove(user)"
                        >
                            <i class="fa-solid fa-trash" aria-hidden="true"></i>
                        </button>
                    </li>
                </ul>
            </div>
            <template #foot>
                <RouterLink :to="{ name: 'user-new' }" class="btn btn-primary">
                    <i class="fa-solid fa-plus"></i> {{ t('app.users.new') }}
                </RouterLink>
            </template>
        </AppSheet>
    </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from '../components/AppSheet.vue';
import { INVALID_DATA_STATUS } from '../api/client.js';
import { useAuthStore } from '../stores/auth.js';
import { useUsersStore } from '../stores/users.js';
import { getApiErrorText, translateErrors } from '../errorTexts.js';

const { t } = useI18n();
const auth = useAuthStore();
const users = useUsersStore();
const error = ref(null);
const deleteError = ref(null);

//By name, the order of the list
const sortedUsers = computed(function () {
    return Object.values(users.usersById).sort(function (a, b) {
        return a.name.localeCompare(b.name);
    });
});

onMounted(load);

async function load() {
    try {
        await users.loadUsers();
    } catch (loadError) {
        error.value = loadError;
        throw loadError;
    }
}

//The API answers the codes of what blocks the delete: "self", "has_playlists"...
async function remove(user) {
    if (!window.confirm(t('app.users.deleteConfirm', { name: user.name }))) {
        return;
    }
    deleteError.value = null;
    try {
        await users.deleteUser(user.id);
    } catch (deleteFailure) {
        if (deleteFailure.statusCode !== INVALID_DATA_STATUS) {
            deleteError.value = getApiErrorText(deleteFailure);
            return;
        }
        const texts = translateErrors(deleteFailure.errors, 'app.validation');
        deleteError.value = Object.values(texts).join(' ');
    }
}

function getPermissionLabels(user) {
    if (user.permissions.length === 0) {
        return t('app.users.none');
    }
    const labels = [];
    for (const permission of user.permissions) {
        labels.push(t('app.permissions.' + permission));
    }
    return labels.join(', ');
}
</script>
