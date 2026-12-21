<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('playlistsongs.addTitle', { count: openedCount }, openedCount)"
        class="add-to-playlist-dialog"
        @update:model-value="setOpen"
    >
        <p v-if="isLoading" class="message">{{ t('playlistsongs.loading') }}</p>
        <template v-else-if="listing.error === null && ownPlaylists.length === 0">
            <p class="message">{{ t('playlistsongs.noPlaylists') }}</p>
            <RouterLink
                v-if="auth.can('playlists.create')"
                :to="{ name: 'playlist-new' }"
                class="btn btn-primary"
                @click="setOpen(false)"
            >
                <i class="fa-solid fa-plus"></i> {{ t('playlistsongs.newPlaylist') }}
            </RouterLink>
        </template>
        <div v-else-if="ownPlaylists.length > 0" class="playlist-list">
            <button
                v-for="playlist in ownPlaylists"
                :key="playlist.id"
                type="button"
                class="btn btn-secondary playlist-pick"
                :class="{ 'is-picked': playlist.id === pickedId }"
                :aria-pressed="playlist.id === pickedId ? 'true' : 'false'"
                :disabled="isSending"
                @click="pick(playlist)"
            >
                <span class="name">{{ playlist.name }}</span>
                <span class="playlist-count">
                    {{ t('playlistsongs.songCount', { count: playlist.song_count }, playlist.song_count) }}
                    <template v-if="playlist.expires_at !== null">· {{ t('playlistsongs.temporary') }}</template>
                </span>
            </button>
            <InfiniteScroll
                :disabled="!listings.hasMore(OWN_PLAYLISTS_KEY) || listing.error !== null"
                :loading="listing.isLoading"
                @load-more="listings.loadMore(OWN_PLAYLISTS_KEY)"
            />
        </div>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('playlistsongs.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isSending || pickedId === null"
                @click="send"
            >
                <i class="fa-solid fa-list-ul"></i> {{ t('playlistsongs.add') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import InfiniteScroll from './InfiniteScroll.vue';
import { addPlaylistSongs } from '../api/playlists.js';
import { useAuthStore } from '../stores/auth.js';
import { useListingsStore } from '../stores/listings.js';
import { useToastStore } from '../stores/toasts.js';

//The listing of the playlists the user edits
const OWN_PLAYLISTS_KEY = 'own-playlists';

const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The ids of the songs to add
    songIds: {
        type: Array,
        default: function () {
            return [];
        }
    }
});
const emit = defineEmits(['update:modelValue', 'added']);

const { t } = useI18n();
const auth = useAuthStore();
const listings = useListingsStore();
const toasts = useToastStore();
const listing = computed(function () {
    return listings.of(OWN_PLAYLISTS_KEY);
});
const isLoading = computed(function () {
    return listing.value.total === null && listing.value.error === null;
});
//The playlists the user edits, in the order of the listing
const ownPlaylists = computed(function () {
    return listings.rowsOf(OWN_PLAYLISTS_KEY);
});
const pickedId = ref(null);
const pickedName = ref('');
const isSending = ref(false);
//How many songs the dialog was opened with: the title keeps it after the selection clears
const openedCount = ref(0);

//The form starts again each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        //Keeps the count the dialog opened with
        openedCount.value = props.songIds.length;
        start();
    } else {
        listings.close(OWN_PLAYLISTS_KEY);
    }
});

//The window of a song takes its dialog with it when the song goes, maybe while it is open
onBeforeUnmount(function () {
    if (props.modelValue) {
        listings.close(OWN_PLAYLISTS_KEY);
    }
});

function setOpen(value) {
    emit('update:modelValue', value);
}

//Clears the form and loads the playlists
function start() {
    pickedId.value = null;
    pickedName.value = '';
    load();
}

//Only the playlists the user edits: the others are read only for it
function load() {
    listings.open(OWN_PLAYLISTS_KEY, 'playlists', {
        filters: {
            editor_id: auth.user.id
        }
    });
}

function pick(playlist) {
    pickedId.value = playlist.id;
    pickedName.value = playlist.name;
}

//The songs go to the end of the picked playlist, the ones it has already are skipped; the parent hears added, the dialog
//closes and a toast says how many went
async function send() {
    const playlistId = pickedId.value;
    const playlistName = pickedName.value;
    isSending.value = true;
    let added = 0;
    try {
        const answer = await addPlaylistSongs(playlistId, props.songIds);
        added = answer.added;
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isSending.value = false;
    }
    const skipped = props.songIds.length - added;
    let text = t('playlistsongs.added', { added: added, name: playlistName }, added);
    if (skipped > 0) {
        text += ' ' + t('playlistsongs.skipped', { n: skipped }, skipped);
    }
    emit('added', added);
    toasts.showSuccess(text);
    setOpen(false);
}
</script>
