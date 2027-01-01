<template>
    <section class="page radio-view container-xxl">
        <AppLoading v-if="!isReady && radio === undefined && !hasLoadFailed" />
        <StateMessage v-if="hasLoadFailed && radio === undefined" can-retry @retry="load" />
        <StateMessage v-else-if="isReady && radio === undefined" :text="t('radios.notFound')" />
        <template v-else-if="radio !== undefined">
            <PageHeader :title="radio.name">
                <template #before>
                    <IconButton icon="arrow-left" :label="t('radios.back')" is-icon-only :to="{ name: 'radios' }" />
                </template>
                <template #note>
                    <!-- Who has the key of the discover reads it there -->
                    <span v-if="radio.is_discovering && !canDiscover" class="total" :title="t('radios.discovering')">
                        <span class="ov-ring" aria-hidden="true"></span> {{ t('radios.discovering') }}
                    </span>
                    <span v-if="radio.is_loading_source" class="total" :title="t('radios.loadingSource')">
                        <span class="ov-ring" aria-hidden="true"></span> {{ t('radios.loadingSource') }}
                    </span>
                    <span class="lcd-tag">{{ t('radios.modes.' + radio.mode + '.name') }}</span>
                </template>
                <template v-if="radio.can_edit || canMakePlaylist" #actions>
                    <!-- Whoever sees the radio and makes playlists saves its queue as one of its own -->
                    <IconButton
                        v-if="canMakePlaylist"
                        class="action-tile small"
                        icon="list"
                        :label="t('radios.makePlaylist')"
                        @click="isMakePlaylistOpen = true"
                    />
                    <!-- Only its editors change it -->
                    <template v-if="radio.can_edit">
                        <IconButton
                            v-if="canDiscover"
                            class="action-tile small"
                            icon="wand-magic-sparkles"
                            :label="discoverText"
                            :is-running="radio.is_discovering"
                            @click="isDiscoverOpen = true"
                        />
                        <IconButton
                            v-if="auth.can('library.add')"
                            class="action-tile small"
                            icon="plus"
                            :label="t('radios.addSource')"
                            @click="openSource"
                        />
                        <IconButton
                            class="action-tile small"
                            icon="share-nodes"
                            :label="t('radios.share')"
                            @click="toggleSharing"
                        />
                        <IconButton
                            class="action-tile small"
                            icon="pen"
                            variant="primary"
                            :label="t('radios.rename')"
                            @click="isRenameOpen = true"
                        />
                        <IconButton
                            class="action-tile small"
                            icon="trash"
                            variant="danger"
                            :label="t('radios.delete')"
                            @click="isDeleteOpen = true"
                        />
                    </template>
                </template>
            </PageHeader>

            <div class="inside">
                <!-- The player and the sharing, over the queue; on a narrow screen the player comes first -->
                <div class="side">
                    <RadioPlayer :radio="radio" :listing="listing" />

                    <!-- The speakers of the radio: only who manages them sees them -->
                    <RadioDevices v-if="auth.can('settings.manage')" :radio="radio" />

                    <!-- Who it is shared with and its mode -->
                    <RadioSharing v-if="radio.can_edit && isSharingOpen" :radio="radio" />
                </div>

                <AppSheet
                    class="queue-sheet"
                    :title="t('radios.queueTitle')"
                    icon="list"
                    :shell-class="shellClass"
                    :note="t('app.library.total', { total: listing.total ?? 0 }, listing.total ?? 0)"
                >
                    <template v-if="radio.can_edit && (listing.total ?? 0) > 1" #head>
                        <IconButton
                            icon="arrow-down-short-wide"
                            :label="t('radios.sort')"
                            is-icon-only
                            @click="isSortOpen = true"
                        />
                    </template>
                    <StateMessage
                        v-if="listing.total === 0 && !radio.is_discovering && !radio.is_loading_source"
                        class="queue-empty"
                        :text="t('radios.emptyQueue')"
                    />
                    <ol class="queue-rows">
                        <template v-for="(songId, index) in listing.ids" :key="songId">
                            <RadioSongRow
                                v-if="songs.byId[songId] !== undefined"
                                :song="songs.byId[songId]"
                                :radio="radio"
                                :listing="listing"
                                :place="index + 1"
                                :origin="listing.origins[songId] ?? null"
                                :expiry-text="getExpiryText(songId)"
                                :is-current="index === currentIndex"
                                :is-past="currentIndex !== -1 && index < currentIndex"
                                :is-sounding="isSounding"
                            />
                        </template>
                    </ol>
                    <!-- The songs the discover looks for, after the last song of the queue, until the ones it finds
                         take their place -->
                    <ol v-if="ghosts.length > 0" class="queue-rows queue-ghosts">
                        <RadioGhostRow
                            v-for="(ghost, index) in ghosts"
                            :key="index"
                            :ghost="ghost"
                            :has-drop-room="radio.can_edit"
                        />
                    </ol>
                    <ListingScroll :listing-key="listingKey" is-inline />
                </AppSheet>
            </div>
        </template>

        <RadioNameDialog
            v-model="isRenameOpen"
            :title="t('radios.renameTitle')"
            :confirm-text="t('radios.rename')"
            :name="radio === undefined ? '' : radio.name"
            :is-sending="isRenaming"
            @confirm="renameRadio"
        />

        <RadioNameDialog
            v-model="isMakePlaylistOpen"
            :title="t('radios.makePlaylistTitle', { name: radio === undefined ? '' : radio.name })"
            :confirm-text="t('radios.create')"
            :name="radio === undefined ? '' : radio.name"
            :is-sending="isMakingPlaylist"
            @confirm="makePlaylist"
        />

        <RadioDiscoverDialog v-if="radio !== undefined" v-model="isDiscoverOpen" :radio="radio" />

        <AppDialog
            v-model="isSourceOpen"
            :title="t('radios.addSourceTitle', { name: radio === undefined ? '' : radio.name })"
        >
            <AppLoading v-if="forms === null" />
            <StateMessage v-else-if="forms.length === 0" :text="t('radio.add.noTypes')" is-inline />
            <form v-else @submit.prevent="sendSource">
                <SourceFields
                    v-model:form-index="formIndex"
                    v-model:reference="reference"
                    :form-options="formOptions"
                    :selected-form="selectedForm"
                />
            </form>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isSourceOpen = false">
                    {{ t('radios.cancel') }}
                </button>
                <button
                    type="button"
                    class="btn btn-primary"
                    :class="{ loading: isSendingSource }"
                    :disabled="isSendingSource || selectedForm === null || !isComplete"
                    @click="sendSource"
                >
                    {{ t('radios.addSourceSend') }}
                </button>
            </template>
        </AppDialog>

        <AppDialog
            v-model="isSortOpen"
            :title="t('radios.sortTitle', { name: radio === undefined ? '' : radio.name })"
        >
            <p>{{ t('radios.sortHint') }}</p>
            <div class="queue-orders">
                <button
                    v-for="order in QUEUE_ORDERS"
                    :key="order"
                    type="button"
                    class="btn btn-secondary"
                    :disabled="isSorting"
                    @click="sortQueue(order)"
                >
                    {{ t('radios.orders.' + order) }}
                </button>
            </div>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isSortOpen = false">
                    {{ t('radios.cancel') }}
                </button>
            </template>
        </AppDialog>

        <ConfirmDialog
            v-model="isDeleteOpen"
            :title="t('radios.deleteTitle', { name: radio === undefined ? '' : radio.name })"
            :text="t('radios.deleteText')"
            :confirm-text="t('radios.delete')"
            :is-busy="isDeleting"
            @confirm="confirmDelete"
        />
    </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import AppDialog from '../components/AppDialog.vue';
import ConfirmDialog from '../components/ConfirmDialog.vue';
import AppLoading from '../components/AppLoading.vue';
import AppSheet from '../components/AppSheet.vue';
import IconButton from '../components/IconButton.vue';
import ListingScroll from '../components/ListingScroll.vue';
import PageHeader from '../components/PageHeader.vue';
import RadioDevices from '../components/RadioDevices.vue';
import RadioDiscoverDialog from '../components/RadioDiscoverDialog.vue';
import RadioGhostRow from '../components/RadioGhostRow.vue';
import RadioPlayer from '../components/RadioPlayer.vue';
import RadioNameDialog from '../components/RadioNameDialog.vue';
import RadioSharing from '../components/RadioSharing.vue';
import RadioSongRow from '../components/RadioSongRow.vue';
import SourceFields from '../components/SourceFields.vue';
import StateMessage from '../components/StateMessage.vue';
import { useBusyRequest } from '../composables/useBusyRequest.js';
import { useListing } from '../composables/useListing.js';
import { makePlaylistFromRadio } from '../api/playlists.js';
import { addRadioSource, sortRadioSongs } from '../api/radios.js';
import { useSourceForm } from '../sourceForm.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore, useRadiosStore, useSongsStore } from '../stores/library.js';
import { useListingsStore } from '../stores/listings.js';
import { usePlayerStore } from '../stores/player.js';
import { useToastStore } from '../stores/toasts.js';
import { getRadioShellClass } from '../songDisplay.js';
import { formatApiDateTime, refText } from '../utils.js';

const props = defineProps({
    id: { type: Number, required: true }
});

//The backend answers 404 for a radio it does not have, or one that is private and not shared with the user
const NOT_FOUND_STATUS = 404;
//What this page is called when it tells the player which radio it shows
const PLAYER_KEY = 'radio';
//The orders the queue can be put in, as the dialog offers them
const QUEUE_ORDERS = ['random', 'artist', 'album', 'title', 'arrival'];

//One radio: its queue in order, as the card grid of a playlist, and what its works do. The WS says when the queue or a
//work of the radio changes (stores/ws.js): the radio is read again and the open list too, so nothing is polled
const { t, locale } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const radios = useRadiosStore();
const playlists = usePlaylistsStore();
const songs = useSongsStore();
const listings = useListingsStore();
const player = usePlayerStore();
const toasts = useToastStore();
const { forms, formIndex, reference, selectedForm, isComplete, formOptions, loadForms } = useSourceForm();
//Asking for the radio failed: the not found text does not show, the toast said what failed
const hasLoadFailed = ref(false);
const isReady = ref(false);
const isRenameOpen = ref(false);
const isRenaming = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const isSourceOpen = ref(false);
const isSharingOpen = ref(false);
const isSendingSource = ref(false);
//The dialog of the discover, the manual one and the automatic one
const isDiscoverOpen = ref(false);
//The dialog that names the playlist made from the queue, and its request
const isMakePlaylistOpen = ref(false);
const isMakingPlaylist = ref(false);
//The dialog that puts the queue in another order, and its request
const isSortOpen = ref(false);
const { isBusy: isSorting, run: runSort } = useBusyRequest();

const radio = computed(function () {
    return radios.byId[props.id];
});

//Whether the page has the key of the discover, which also says when one is going
const canDiscover = computed(function () {
    return radio.value.can_edit && auth.can('library.add');
});

const canMakePlaylist = computed(function () {
    return auth.can('playlists.create');
});

const discoverText = computed(function () {
    return radio.value.is_discovering ? t('radios.discovering') : t('radios.discover');
});

//The queue of the radio, in its order
const listingKey = computed(function () {
    return 'radio:' + props.id;
});

const { listing } = useListing(listingKey, 'radio-songs', function () {
    return { id: props.id };
});

//The ghosts of what the discover looks for go after the last song of the queue, so only once its last page is there
const ghosts = computed(function () {
    if (radio.value === undefined || listings.hasMore(listingKey.value)) {
        return [];
    }
    return radio.value.discover_ghosts;
});

//The colour of the radio, from its id
const shellClass = computed(function () {
    return getRadioShellClass(radio.value);
});

//Its playback as the server last said it; undefined until the first answer
const playback = computed(function () {
    return player.states[props.id];
});

//The place of the song that is on in the part of the queue that is loaded; -1 when it is not there or nothing is on
const currentIndex = computed(function () {
    if (playback.value === undefined || playback.value.song_id === null) {
        return -1;
    }
    return listing.value.ids.indexOf(playback.value.song_id);
});

const isSounding = computed(function () {
    return playback.value !== undefined && playback.value.song_id !== null && !playback.value.is_paused;
});

//The list of the radio opens for its id, and the one of the old id closes
watch(function () {
    return props.id;
}, function () {
    //Its playback is read, and the WS says when it changes
    player.show(PLAYER_KEY, [props.id]).catch(toasts.showError);
    load();
}, { immediate: true });

//Leaving the page does not stop the sound of this browser if it listens to this radio (the audio is in the listener of the
//app); the page only stops reading the playback
onBeforeUnmount(function () {
    player.hide(PLAYER_KEY);
});

//The radio is asked for; a 404 shows the not found text
async function load() {
    hasLoadFailed.value = false;
    isReady.value = false;
    try {
        await radios.fetch([props.id]);
    } catch (loadError) {
        if (loadError.statusCode !== NOT_FOUND_STATUS) {
            hasLoadFailed.value = true;
            toasts.showError(loadError);
        }
    } finally {
        isReady.value = true;
    }
}

//When a temporary song goes; empty for one that stays
function getExpiryText(songId) {
    const song = songs.byId[songId];
    if (song.expires_at !== null && song.expires_at !== undefined) {
        return t('radios.expiresLine', { date: formatApiDateTime(song.expires_at, locale.value) });
    }
    return '';
}

//The forms of the sources are asked for the first time the dialog opens
function openSource() {
    isSourceOpen.value = true;
    if (forms.value === null) {
        loadForms();
    }
}

//The source is queued once for the radio, as a download of the Add page is
async function sendSource() {
    if (isSendingSource.value || selectedForm.value === null || !isComplete.value) {
        return;
    }
    isSendingSource.value = true;
    const referenceText = refText(reference.value);
    try {
        const answer = await addRadioSource(props.id, selectedForm.value.type, reference.value);
        const key = answer.queued ? 'radios.sourceQueued' : 'radios.sourceAlreadyQueued';
        toasts.showSuccess(t(key, { text: referenceText }));
        reference.value = {};
        isSourceOpen.value = false;
    } catch (requestError) {
        toasts.showError(requestError);
    } finally {
        isSendingSource.value = false;
    }
}

//The panel opens with the users the radio has now: it starts again each time
function toggleSharing() {
    isSharingOpen.value = !isSharingOpen.value;
}

async function renameRadio(name) {
    isRenaming.value = true;
    try {
        await radios.save([{ id: props.id, name: name }]);
    } catch (requestError) {
        toasts.showError(requestError);
        return;
    } finally {
        isRenaming.value = false;
    }
    isRenameOpen.value = false;
}

//A new playlist with the songs the queue has now; its page opens
async function makePlaylist(name) {
    isMakingPlaylist.value = true;
    let made = null;
    try {
        made = playlists.put(await makePlaylistFromRadio(props.id, name));
    } catch (requestError) {
        toasts.showError(requestError);
        return;
    } finally {
        isMakingPlaylist.value = false;
    }
    isMakePlaylistOpen.value = false;
    toasts.showSuccess(t('radios.playlistMade', { name: made.name }));
    const target = {
        name: 'playlist',
        params: {
            id: made.id
        }
    };
    router.push(target);
}

//The WS says the queue changed and the open list is read again in its new order
async function sortQueue(order) {
    const isSorted = await runSort(async function () {
        await sortRadioSongs(props.id, order);
    });
    if (isSorted) {
        isSortOpen.value = false;
    }
}

//Leaves the page once it is gone
async function confirmDelete() {
    isDeleting.value = true;
    try {
        await radios.remove([props.id]);
    } catch (requestError) {
        toasts.showError(requestError);
        return;
    } finally {
        isDeleting.value = false;
    }
    isDeleteOpen.value = false;
    router.push({ name: 'radios' });
}
</script>
