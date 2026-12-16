<template>
    <section class="users-view">
        <AppSheet
            :title="t('app.users.title')"
            icon="person"
            :note="isLoaded ? t('app.users.total', { total: listing.total }, listing.total) : null"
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
                <p v-else-if="isLoaded && userRows.length === 0" class="notice">
                    <span class="lcd-tag dim">{{ t('app.form.nothing') }}</span>
                    <span>{{ t('app.users.empty') }}</span>
                </p>
                <ul v-else-if="isLoaded" class="spines">
                    <li
                        v-for="user in userRows"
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
                <InfiniteScroll
                    :disabled="!listings.hasMore(USERS_KEY) || listing.error !== null"
                    :loading="listing.isLoading"
                    @load-more="listings.loadMore(USERS_KEY)"
                />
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
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from '../components/AppSheet.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import { useAuthStore } from '../stores/auth.js';
import { useListingsStore } from '../stores/listings.js';
import { useUsersStore } from '../stores/library.js';
import { getApiErrorText } from '../errorTexts.js';

//The listing of the users, by name
const USERS_KEY = 'users';

const { t } = useI18n();
const auth = useAuthStore();
const listings = useListingsStore();
const usersStore = useUsersStore();
const deleteError = ref(null);

const listing = computed(function () {
    return listings.of(USERS_KEY);
});
const error = computed(function () {
    return listing.value.error;
});
const isLoaded = computed(function () {
    return listing.value.total !== null;
});
const userRows = computed(function () {
    return listings.rowsOf(USERS_KEY);
});

onMounted(function () {
    listings.open(USERS_KEY, 'users', {
        sort: 'name'
    });
});

onBeforeUnmount(function () {
    listings.close(USERS_KEY);
});

//What blocks the delete (a user with playlists, for one) comes as the backend says it
async function remove(user) {
    if (!window.confirm(t('app.users.deleteConfirm', { name: user.name }))) {
        return;
    }
    deleteError.value = null;
    try {
        await usersStore.remove([user.id]);
        await listings.refresh(USERS_KEY);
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
