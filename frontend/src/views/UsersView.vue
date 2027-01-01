<template>
    <section class="users-view">
        <AppSheet
            :title="t('app.users.title')"
            icon="person"
            :note="isLoaded ? t('app.users.total', { total: listing.total }, listing.total) : null"
        >
            <div class="body">
                <p v-if="isLoaded && userRows.length === 0" class="notice">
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
                        <IconButton
                            icon="pen"
                            :label="t('app.users.edit')"
                            is-icon-only
                            :to="{ name: 'user-edit', params: { id: user.id } }"
                        />
                        <IconButton
                            :disabled="user.id === auth.user.id"
                            icon="trash"
                            variant="danger"
                            :label="t('app.users.delete')"
                            is-icon-only
                            @click="askRemove(user)"
                        />
                    </li>
                </ul>
                <ListingScroll :listing-key="USERS_KEY" is-inline />
            </div>
            <template #foot>
                <IconButton icon="plus" variant="primary" :label="t('app.users.new')" :to="{ name: 'user-new' }" />
            </template>
        </AppSheet>
        <ConfirmDialog
            v-model="isDeleteOpen"
            :title="t('app.users.deleteTitle', { name: pendingUser === null ? '' : pendingUser.name })"
            :text="t('app.users.deleteText')"
            :confirm-text="t('app.users.delete')"
            icon="trash"
            :is-busy="isDeleting"
            @confirm="remove"
        />
    </section>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from '../components/AppSheet.vue';
import ConfirmDialog from '../components/ConfirmDialog.vue';
import IconButton from '../components/IconButton.vue';
import ListingScroll from '../components/ListingScroll.vue';
import { useListing } from '../composables/useListing.js';
import { useAuthStore } from '../stores/auth.js';
import { useUsersStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';

//The listing of the users, by name
const USERS_KEY = 'users';

const { t } = useI18n();
const auth = useAuthStore();
const usersStore = useUsersStore();
const toasts = useToastStore();
//The user the delete dialog asks about
const pendingUser = ref(null);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);

const { listing, rows: userRows, refresh } = useListing(USERS_KEY, 'users', {
    sort: 'name'
});
const isLoaded = computed(function () {
    return listing.value.total !== null;
});

//What blocks the delete (a user with playlists, for one) comes as the backend says it
function askRemove(user) {
    pendingUser.value = user;
    isDeleteOpen.value = true;
}

async function remove() {
    isDeleting.value = true;
    try {
        await usersStore.remove([pendingUser.value.id]);
        await refresh();
    } catch (deleteFailure) {
        toasts.showError(deleteFailure);
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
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
