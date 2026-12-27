<template>
    <section class="page radio-view container-xxl">
        <AppLoading v-if="!isReady && radio === undefined && !hasLoadFailed" />
        <p v-if="isReady && radio === undefined && !hasLoadFailed" class="message">{{ t('radios.notFound') }}</p>
        <template v-else-if="radio !== undefined">
            <div class="header">
                <RouterLink
                    :to="{ name: 'radios' }"
                    class="btn btn-secondary btn-icon"
                    :title="t('radios.back')"
                    :aria-label="t('radios.back')"
                >
                    <i class="fa-solid fa-arrow-left" aria-hidden="true"></i>
                </RouterLink>
                <h1 class="title" :title="radio.name">{{ radio.name }}</h1>
                <!-- Who has the key of the discover reads it there -->
                <span v-if="radio.is_discovering && !canDiscover" class="total" :title="t('radios.discovering')">
                    <span class="ov-ring" aria-hidden="true"></span> {{ t('radios.discovering') }}
                </span>
                <span v-if="radio.is_loading_source" class="total" :title="t('radios.loadingSource')">
                    <span class="ov-ring" aria-hidden="true"></span> {{ t('radios.loadingSource') }}
                </span>
                <span class="lcd-tag">{{ t('radios.modes.' + radio.mode + '.name') }}</span>
                <div v-if="radio.can_edit || canMakePlaylist" class="actions">
                    <!-- Whoever sees the radio and makes playlists saves its queue as one of its own -->
                    <button
                        v-if="canMakePlaylist"
                        type="button"
                        class="btn btn-secondary"
                        :title="t('radios.makePlaylist')"
                        :aria-label="t('radios.makePlaylist')"
                        @click="isMakePlaylistOpen = true"
                    >
                        <i class="fa-solid fa-list" aria-hidden="true"></i>
                        <span class="label">{{ t('radios.makePlaylist') }}</span>
                    </button>
                    <!-- Only its editors change it -->
                    <template v-if="radio.can_edit">
                        <button
                            v-if="canDiscover"
                            type="button"
                            class="btn btn-secondary"
                            :title="discoverText"
                            :aria-label="discoverText"
                            @click="isDiscoverOpen = true"
                        >
                            <span v-if="radio.is_discovering" class="ov-ring" aria-hidden="true"></span>
                            <i v-else class="fa-solid fa-wand-magic-sparkles" aria-hidden="true"></i>
                            <span class="label">{{ discoverText }}</span>
                        </button>
                        <button
                            v-if="auth.can('library.add')"
                            type="button"
                            class="btn btn-secondary"
                            :title="t('radios.addSource')"
                            :aria-label="t('radios.addSource')"
                            @click="openSource"
                        >
                            <i class="fa-solid fa-plus" aria-hidden="true"></i>
                            <span class="label">{{ t('radios.addSource') }}</span>
                        </button>
                        <button
                            type="button"
                            class="btn btn-secondary"
                            :title="t('radios.share')"
                            :aria-label="t('radios.share')"
                            @click="toggleSharing"
                        >
                            <i class="fa-solid fa-share-nodes" aria-hidden="true"></i>
                            <span class="label">{{ t('radios.share') }}</span>
                        </button>
                        <button
                            type="button"
                            class="btn btn-primary"
                            :title="t('radios.rename')"
                            :aria-label="t('radios.rename')"
                            @click="isRenameOpen = true"
                        >
                            <i class="fa-solid fa-pen" aria-hidden="true"></i>
                            <span class="label">{{ t('radios.rename') }}</span>
                        </button>
                        <button
                            type="button"
                            class="btn btn-danger"
                            :title="t('radios.delete')"
                            :aria-label="t('radios.delete')"
                            @click="isDeleteOpen = true"
                        >
                            <i class="fa-solid fa-trash" aria-hidden="true"></i>
                            <span class="label">{{ t('radios.delete') }}</span>
                        </button>
                    </template>
                </div>
            </div>

            <div class="inside">
                <!-- The player and the sharing, over the queue; on a narrow screen the player comes first -->
                <div class="side">
                    <RadioPlayer :radio="radio" :listing="listing" />

                    <!-- Who it is shared with and its mode -->
                    <div v-if="radio.can_edit && isSharingOpen" class="sharing">
                        <Form class="sharing-users" @submit="saveUsers">
                            <SharedUsers v-model="users" :locked-user-id="null" />
                            <div class="sharing-actions">
                                <button
                                    type="submit"
                                    class="btn btn-primary"
                                    :class="{ loading: isSavingUsers }"
                                    :disabled="isSavingUsers || !isUsersChanged"
                                >
                                    {{ t('radios.shareSave') }}
                                </button>
                            </div>
                        </Form>
                        <RadioModeSheet class="sharing-mode" :radio="radio" />
                    </div>
                </div>

                <AppSheet
                    class="queue-sheet"
                    :title="t('radios.queueTitle')"
                    icon="list"
                    :shell-class="shellClass"
                    :note="t('app.library.total', { total: listing.total ?? 0 }, listing.total ?? 0)"
                >
                    <p v-if="listing.total === 0 && !radio.is_discovering && !radio.is_loading_source" class="queue-empty">
                        {{ t('radios.emptyQueue') }}
                    </p>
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
                    <!-- The songs the discover looks for, after the last song of the queue, until the ones it finds take their place -->
                    <ol v-if="ghosts.length > 0" class="queue-rows queue-ghosts">
                        <li v-for="(ghost, index) in ghosts" :key="index" class="queue-row ghost" :title="t('radios.ghost')">
                            <div class="pick">
                                <span class="place"><i class="fa-solid fa-ghost" aria-hidden="true"></i></span>
                                <span class="row-disc" aria-hidden="true"></span>
                                <span class="row-label">
                                    <span class="row-name">{{ ghost.title }}</span>
                                    <span class="row-sub">{{ ghost.artists.join(', ') }}</span>
                                </span>
                                <span class="facts">
                                    <span>{{ ghost.duration === null ? '' : formatDuration(ghost.duration) }}</span>
                                    <span class="origin"><span class="ov-ring" aria-hidden="true"></span> {{ t('radios.ghostSearching') }}</span>
                                </span>
                            </div>
                            <!-- The room of the buttons of a song row, so the facts of a ghost line up with theirs -->
                            <span class="btn-icon" aria-hidden="true"></span>
                            <span v-if="radio.can_edit" class="btn-icon" aria-hidden="true"></span>
                        </li>
                    </ol>
                    <InfiniteScroll
                        :disabled="!listings.hasMore(listingKey) || listing.error !== null"
                        :loading="listing.isLoading"
                        @load-more="listings.loadMore(listingKey)"
                    />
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
            <AppLoading v-if="types === null" />
            <p v-else-if="types.length === 0" class="message">{{ t('radio.add.noTypes') }}</p>
            <form v-else @submit.prevent="sendSource">
                <SourceFields
                    v-model:type="type"
                    v-model:reference="reference"
                    :type-options="typeOptions"
                    :selected-type="selectedType"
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
                    :disabled="isSendingSource || selectedType === null || !isComplete"
                    @click="sendSource"
                >
                    {{ t('radios.addSourceSend') }}
                </button>
            </template>
        </AppDialog>

        <AppDialog v-model="isDeleteOpen" :title="t('radios.deleteTitle', { name: radio === undefined ? '' : radio.name })">
            <p>{{ t('radios.deleteText') }}</p>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isDeleteOpen = false">
                    {{ t('radios.cancel') }}
                </button>
                <button
                    type="button"
                    class="btn btn-danger"
                    :class="{ loading: isDeleting }"
                    :disabled="isDeleting"
                    @click="confirmDelete"
                >
                    {{ t('radios.delete') }}
                </button>
            </template>
        </AppDialog>
    </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink, useRouter } from 'vue-router';
import { Form } from 'vee-validate';
import AppDialog from '../components/AppDialog.vue';
import AppLoading from '../components/AppLoading.vue';
import AppSheet from '../components/AppSheet.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import RadioDiscoverDialog from '../components/RadioDiscoverDialog.vue';
import RadioModeSheet from '../components/RadioModeSheet.vue';
import RadioPlayer from '../components/RadioPlayer.vue';
import RadioNameDialog from '../components/RadioNameDialog.vue';
import SharedUsers from '../components/SharedUsers.vue';
import RadioSongRow from '../components/RadioSongRow.vue';
import SourceFields from '../components/SourceFields.vue';
import { makePlaylistFromRadio } from '../api/playlists.js';
import { addRadioSource } from '../api/radios.js';
import { useSourceForm } from '../sourceForm.js';
import { useAuthStore } from '../stores/auth.js';
import { usePlaylistsStore, useRadiosStore, useSongsStore } from '../stores/library.js';
import { useListingsStore } from '../stores/listings.js';
import { usePlayerStore } from '../stores/player.js';
import { useToastStore } from '../stores/toasts.js';
import { formatDuration, getRadioShellClass } from '../songDisplay.js';
import { formatApiDateTime, refText } from '../utils.js';

const props = defineProps({
    id: { type: Number, required: true }
});

//The backend answers 404 for a radio it does not have, or one that is private and not shared with the user
const NOT_FOUND_STATUS = 404;
//What this page is called when it tells the player which radio it shows
const PLAYER_KEY = 'radio';

//One radio: its queue in order, as the card grid of a playlist, and what its works do. The WS says when the queue or a work
//of the radio changes (stores/ws.js): the radio is read again and the open list too, so nothing is polled
const { t, locale } = useI18n();
const router = useRouter();
const auth = useAuthStore();
const radios = useRadiosStore();
const playlists = usePlaylistsStore();
const songs = useSongsStore();
const listings = useListingsStore();
const player = usePlayerStore();
const toasts = useToastStore();
const { types, type, reference, selectedType, isComplete, typeOptions, loadTypes } = useSourceForm();
//Asking for the radio failed: the not found text does not show, the toast said what failed
const hasLoadFailed = ref(false);
const isReady = ref(false);
const isRenameOpen = ref(false);
const isRenaming = ref(false);
const isDeleteOpen = ref(false);
const isDeleting = ref(false);
const isSourceOpen = ref(false);
//The sharing of the radio is a panel its editors open: who it is shared with, as {user_id, user_name, can_edit}, is a copy
//the form changes until it is saved, and the mode has its own sheet
const isSharingOpen = ref(false);
const users = ref([]);
const loadedUsers = ref('');
const isSavingUsers = ref(false);
const isSendingSource = ref(false);
//The dialog of the discover, the manual one and the automatic one
const isDiscoverOpen = ref(false);
//The dialog that names the playlist made from the queue, and its request
const isMakePlaylistOpen = ref(false);
const isMakingPlaylist = ref(false);
//The list of the songs this page holds open
let openedKey = null;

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

//The copy of the users differs from the ones the radio has
const isUsersChanged = computed(function () {
    return JSON.stringify(buildUsers()) !== loadedUsers.value;
});

//The queue of the radio, in its order
const listingKey = computed(function () {
    return 'radio:' + props.id;
});

const listing = computed(function () {
    return listings.of(listingKey.value);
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
    if (openedKey !== null) {
        listings.close(openedKey);
    }
    openedKey = listingKey.value;
    listings.open(listingKey.value, 'radio-songs', { id: props.id });
    //Its playback is read, and the WS says when it changes
    player.show(PLAYER_KEY, [props.id]).catch(toasts.showError);
    load();
}, { immediate: true });

//Leaving the page ends the sound of this browser (the audio is in the player, which goes with the page); the radio goes on
onBeforeUnmount(function () {
    listings.close(listingKey.value);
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

//The types of source are asked for the first time the dialog opens
function openSource() {
    isSourceOpen.value = true;
    if (types.value === null) {
        loadTypes();
    }
}

//The source is queued once for the radio, as a download of the Add page is
async function sendSource() {
    if (isSendingSource.value || selectedType.value === null || !isComplete.value) {
        return;
    }
    isSendingSource.value = true;
    const referenceText = refText(reference.value);
    try {
        const answer = await addRadioSource(props.id, type.value, reference.value);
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

//The panel opens with the users the radio has now
function toggleSharing() {
    isSharingOpen.value = !isSharingOpen.value;
    if (isSharingOpen.value) {
        fillUsers();
    }
}

function fillUsers() {
    users.value = [];
    for (const user of radio.value.users) {
        users.value.push({
            user_id: user.user_id,
            user_name: user.user_name,
            can_edit: user.can_edit
        });
    }
    loadedUsers.value = JSON.stringify(buildUsers());
}

//The users in the shape of POST /radios/save
function buildUsers() {
    const built = [];
    for (const user of users.value) {
        built.push({ user_id: user.user_id, can_edit: user.can_edit });
    }
    return built;
}

async function saveUsers() {
    isSavingUsers.value = true;
    try {
        await radios.save([{ id: props.id, users: buildUsers() }]);
        toasts.showSuccess(t('radios.shareSaved'));
        fillUsers();
    } catch (requestError) {
        toasts.showError(requestError);
    } finally {
        isSavingUsers.value = false;
    }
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
