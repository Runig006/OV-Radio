<template>
    <section class="page playlist-view container-xxl">
        <p v-if="error !== null" class="message error">
            {{ getApiErrorText(error) }}
        </p>
        <template v-else-if="playlist !== undefined && songIds !== undefined">
            <div class="header">
                <h1 class="title">{{ playlist.name }}</h1>
                <span class="total">
                    {{ t('app.library.total', { total: songIds.length }, songIds.length) }}
                </span>
                <span v-if="isSyncing" class="total">
                    <i class="fa-solid fa-rotate fa-spin"></i> {{ t('app.playlists.syncing') }}
                </span>
                <div v-if="canEdit" class="actions">
                    <button
                        type="button"
                        class="btn btn-secondary"
                        :disabled="isSyncing"
                        @click="playlists.syncPlaylist(id)"
                    >
                        <i class="fa-solid fa-rotate"></i> {{ t('app.playlists.sync') }}
                    </button>
                    <RouterLink :to="{ name: 'playlist-edit', params: { id: id } }" class="btn btn-primary">
                        <i class="fa-solid fa-pen"></i> {{ t('app.playlists.edit') }}
                    </RouterLink>
                    <button type="button" class="btn btn-danger" @click="openDelete">
                        <i class="fa-solid fa-trash"></i> {{ t('app.playlists.delete') }}
                    </button>
                </div>
            </div>

            <ul v-if="syncErrors.length > 0" class="sync-errors">
                <li v-for="syncError in syncErrors" :key="syncError.source">
                    {{ t(getSyncErrorKey(syncError), syncError) }}
                </li>
            </ul>
            <p v-if="songIds.length === 0 && !isSyncing" class="message">
                {{ t('app.library.empty') }}
            </p>
            <div class="card-grid">
                <template v-for="(songId, index) in songIds" :key="index + '-' + songId">
                    <SongCard v-if="songs.byId[songId] !== undefined" :song="songs.byId[songId]" :list-ids="songIds" />
                </template>
            </div>
        </template>

        <AppDialog v-model="isDeleteOpen" :title="t('app.playlists.deleteTitle', { name: deleteName })">
            <label v-if="exclusiveCount > 0" class="choice">
                <input v-model="deleteSongs" type="checkbox">
                {{ t('app.playlists.deleteSongs', { count: exclusiveCount }, exclusiveCount) }}
            </label>
            <p v-if="deleteError !== null" class="delete-error">
                {{ getApiErrorText(deleteError) }}
            </p>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isDeleteOpen = false">
                    {{ t('app.playlists.cancel') }}
                </button>
                <button
                    type="button"
                    class="btn btn-danger"
                    :class="{ loading: isDeleting }"
                    :disabled="isDeleting"
                    @click="confirmDelete"
                >
                    {{ t('app.playlists.delete') }}
                </button>
            </template>
        </AppDialog>
    </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import AppDialog from '../components/AppDialog.vue';
import SongCard from '../components/SongCard.vue';
import { useAuthStore } from '../stores/auth.js';
import { useSongsStore } from '../stores/entities.js';
import { usePlaylistsStore } from '../stores/playlists.js';
import { getApiErrorText } from '../errorTexts.js';

const props = defineProps({
    id: { type: Number, required: true }
});

const { t } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const playlists = usePlaylistsStore();
const songs = useSongsStore();
const error = ref(null);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const deleteName = ref('');
//Songs only this playlist has, asked before the dialog opens; deleteSongs takes them along
const exclusiveCount = ref(0);
const deleteSongs = ref(false);
const deleteError = ref(null);

const playlist = computed(function () {
    return playlists.playlistsById[props.id];
});

//Its entries in order; the songs come from the songs store, which asks for the ones it does not have
const songIds = computed(function () {
    return playlist.value?.song_ids;
});

const canEdit = computed(function () {
    return auth.can('playlists.manage') && playlist.value.user_id === auth.user.id;
});

//{source, error} of each source the last sync could not list; source '*' when the whole sync broke
const syncErrors = computed(function () {
    const errors = playlists.syncErrorsByPlaylist[props.id] ?? {};
    const list = [];
    if (errors['*'] !== undefined) {
        list.push({ source: '*', error: errors['*'] });
    }
    for (const source of playlist.value.sources) {
        if (errors[source.id] !== undefined) {
            list.push({ source: source.reference, error: errors[source.id] });
        }
    }
    return list;
});

function getSyncErrorKey(syncError) {
    return syncError.source === '*' ? 'app.playlists.syncBroke' : 'app.playlists.syncFailed';
}

//Unsynced and not broken: a sync that broke stays unsynced but nothing is running any more
const isSyncing = computed(function () {
    const errors = playlists.syncErrorsByPlaylist[props.id] ?? {};
    return playlist.value.synced_at === null && errors['*'] === undefined;
});

watch(() => props.id, load, { immediate: true });
watch(songIds, function (ids) {
    if (ids !== undefined) {
        songs.ensure(ids).catch(function () {});
    }
}, { immediate: true });

async function load() {
    error.value = null;
    try {
        await playlists.loadPlaylist(props.id);
    } catch (loadError) {
        error.value = loadError;
        throw loadError;
    }
}

//The dialog offers to take the songs only this playlist has; if the count fails, the error is shown in it
async function openDelete() {
    deleteName.value = playlist.value.name;
    deleteSongs.value = false;
    deleteError.value = null;
    try {
        exclusiveCount.value = await playlists.countExclusiveSongs(props.id);
    } catch (countError) {
        exclusiveCount.value = 0;
        deleteError.value = countError;
    }
    isDeleteOpen.value = true;
}

//Leaves the page once it is gone; the store drops it at once
async function confirmDelete() {
    isDeleting.value = true;
    deleteError.value = null;
    try {
        await playlists.deletePlaylist(props.id, deleteSongs.value);
    } catch (requestError) {
        deleteError.value = requestError;
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    router.push({ name: 'playlists' });
}
</script>
