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
import { useAuthStore } from '../stores/auth.js';
import { useUsersStore } from '../stores/library.js';
import { getApiErrorText } from '../errorTexts.js';

const { t } = useI18n();
const auth = useAuthStore();
const users = useUsersStore();
const error = ref(null);
const deleteError = ref(null);

//By name, the order of the list
const sortedUsers = computed(function () {
    return users.rows.slice().sort(function (a, b) {
        return a.name.localeCompare(b.name);
    });
});

onMounted(load);

async function load() {
    try {
        await users.load(false, false);
    } catch (loadError) {
        error.value = loadError;
    }
}

//What blocks the delete (a user with playlists, for one) comes as the backend says it
async function remove(user) {
    if (!window.confirm(t('app.users.deleteConfirm', { name: user.name }))) {
        return;
    }
    deleteError.value = null;
    try {
        await users.remove([user.id]);
    } catch (deleteFailure) {
        deleteError.value = getApiErrorText(deleteFailure);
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
