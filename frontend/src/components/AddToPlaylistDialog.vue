<template>
    <AppDialog
        v-model="isOpen"
        :title="t('playlistsongs.addTitle', { count: openedCount }, openedCount)"
        class="add-to-playlist-dialog"
    >
        <AppLoading v-if="isLoading" />
        <template v-else-if="listing.error === null && ownPlaylists.length === 0">
            <StateMessage :text="t('playlistsongs.noPlaylists')" is-inline />
            <RouterLink
                v-if="auth.can('playlists.create')"
                :to="{ name: 'playlist-new' }"
                class="btn btn-primary"
                @click="isOpen = false"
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
                </span>
            </button>
            <ListingScroll :listing-key="OWN_PLAYLISTS_KEY" is-inline />
        </div>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isOpen = false">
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
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import AppLoading from './AppLoading.vue';
import ListingScroll from './ListingScroll.vue';
import StateMessage from './StateMessage.vue';
import { useListing } from '../composables/useListing.js';
import { addPlaylistSongs } from '../api/playlists.js';
import { useAuthStore } from '../stores/auth.js';
import { useToastStore } from '../stores/toasts.js';

//The listing of the playlists the user edits
const OWN_PLAYLISTS_KEY = 'own-playlists';

const props = defineProps({
    //The ids of the songs to add
    songIds: {
        type: Array,
        default: function () {
            return [];
        }
    }
});
//Whether it is open: v-model
const isOpen = defineModel({ type: Boolean, default: false });
const emit = defineEmits(['added']);

const { t } = useI18n();
const auth = useAuthStore();
const toasts = useToastStore();
//Only the playlists the user edits, read while the dialog is open: the others are read only for it
const { listing, rows: ownPlaylists } = useListing(OWN_PLAYLISTS_KEY, 'playlists', {
    filters: {
        editor_id: auth.user.id
    }
}, isOpen);
const isLoading = computed(function () {
    return listing.value.total === null && listing.value.error === null;
});
const pickedId = ref(null);
const pickedName = ref('');
const isSending = ref(false);
//How many songs the dialog was opened with: the title keeps it after the selection clears
const openedCount = ref(0);

//The form starts again each time it opens
watch(isOpen, function (isShown) {
    if (isShown) {
        //Keeps the count the dialog opened with
        openedCount.value = props.songIds.length;
        pickedId.value = null;
        pickedName.value = '';
    }
});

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
    isOpen.value = false;
}
</script>
