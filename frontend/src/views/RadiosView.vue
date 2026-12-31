<template>
    <section class="page radios-view container-xxl">
        <PageHeader :title="t('radios.title')">
            <template #actions>
                <IconButton icon="plus" variant="primary" :label="t('radios.new')" @click="isNewOpen = true" />
            </template>
        </PageHeader>

        <StateMessage v-if="listing.total === 0" :text="t('radios.empty')" />
        <div v-if="listing.total !== null" class="radio-sheets" :class="{ dragging: heldSpeaker !== null }">
            <!-- The speakers of no radio, only for who manages them; they and the radios are where one is dropped -->
            <AppSheet
                v-if="canManageSpeakers"
                class="speaker-zone free"
                :class="getZoneClass(FREE_PLACE)"
                :data-drop="FREE_PLACE"
                :title="t('radios.devices.freeTitle')"
                icon="speaker"
                :shell-class="FREE_SHELL_CLASS"
                :note="String(speakersByPlace[FREE_PLACE].length)"
                :intro="t('radios.devices.freeHint')"
            >
                <ul v-if="speakersByPlace[FREE_PLACE].length > 0" class="spines">
                    <SpeakerSpine
                        v-for="speaker in speakersByPlace[FREE_PLACE]"
                        :key="speaker.id"
                        :speaker="speaker"
                        :shell-class="FREE_SHELL_CLASS"
                        :refresh="refreshSpeakers"
                        :is-held="isHeld(speaker)"
                        :is-busy="isMovingSpeaker(speaker.id)"
                        has-grip
                        @grab="grabSpeaker(speaker, $event)"
                        @drag="dragSpeaker"
                        @drop="dropSpeaker"
                        @cancel="endDrag"
                        @move="openMove(speaker)"
                    />
                </ul>
                <p v-else-if="speakersListing.total === 0" class="speaker-empty">
                    {{ t('radios.devices.noneSaved') }}
                </p>
                <p v-else-if="speakersListing.total !== null" class="speaker-empty">
                    {{ t('radios.devices.allTaken') }}
                </p>
                <ListingScroll :listing-key="SPEAKERS_KEY" is-inline />
            </AppSheet>

            <template v-for="radio in rows" :key="radio.id">
                <RadioSheet
                    v-if="canManageSpeakers"
                    class="speaker-zone"
                    :class="getZoneClass(String(radio.id))"
                    :data-drop="String(radio.id)"
                    :radio="radio"
                    :note="getCountText(radio)"
                >
                    <ul v-if="getSpeakersOf(radio).length > 0" class="spines">
                        <SpeakerSpine
                            v-for="speaker in getSpeakersOf(radio)"
                            :key="speaker.id"
                            :speaker="speaker"
                            :shell-class="getRadioShellClass(radio)"
                            :refresh="refreshSpeakers"
                            :is-held="isHeld(speaker)"
                            :is-busy="isMovingSpeaker(speaker.id)"
                            has-grip
                            @grab="grabSpeaker(speaker, $event)"
                            @drag="dragSpeaker"
                            @drop="dropSpeaker"
                            @cancel="endDrag"
                            @move="openMove(speaker)"
                        />
                    </ul>
                    <p v-else-if="speakersListing.total !== null" class="speaker-empty">
                        {{ t('radios.devices.dropHere') }}
                    </p>
                </RadioSheet>
                <RadioSheet v-else :radio="radio" />
            </template>
        </div>
        <ListingScroll :listing-key="key" />

        <!-- What follows the pointer, out of the page so nothing cuts it -->
        <Teleport to="body">
            <div
                v-if="heldSpeaker !== null"
                class="spine speaker-ghost"
                :class="heldShellClass"
                :style="{ left: drag.x + 'px', top: drag.y + 'px' }"
                aria-hidden="true"
            >
                <span class="label">
                    <span class="title">{{ getSpeakerName(heldSpeaker) }}</span>
                </span>
            </div>
        </Teleport>

        <SpeakerMoveDialog
            v-model="isMoveOpen"
            :speaker="movingSpeaker"
            :speakers="speakers"
            :is-busy="movingSpeaker !== null && isMovingSpeaker(movingSpeaker.id)"
            @pick="pickRadio"
        />

        <RadioNameDialog
            v-model="isNewOpen"
            :title="t('radios.newTitle')"
            :confirm-text="t('radios.create')"
            :is-sending="isCreating"
            @confirm="createRadio"
        />
    </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import AppSheet from '../components/AppSheet.vue';
import IconButton from '../components/IconButton.vue';
import ListingScroll from '../components/ListingScroll.vue';
import PageHeader from '../components/PageHeader.vue';
import RadioNameDialog from '../components/RadioNameDialog.vue';
import RadioSheet from '../components/RadioSheet.vue';
import SpeakerMoveDialog from '../components/SpeakerMoveDialog.vue';
import SpeakerSpine from '../components/SpeakerSpine.vue';
import StateMessage from '../components/StateMessage.vue';
import { saveDeviceRadio } from '../api/devices.js';
import { useBusyKeys } from '../composables/useBusyRequest.js';
import { useListing } from '../composables/useListing.js';
import { getRadioShellClass, getSpeakerName } from '../songDisplay.js';
import { useAuthStore } from '../stores/auth.js';
import { useRadiosStore, useSongsStore } from '../stores/library.js';
import { usePlayerStore } from '../stores/player.js';
import { useToastStore } from '../stores/toasts.js';
import { useWsStore } from '../stores/ws.js';

const { t } = useI18n();
const router = useRouter();
const radios = useRadiosStore();
const player = usePlayerStore();
const songs = useSongsStore();
const toasts = useToastStore();
const auth = useAuthStore();
const ws = useWsStore();
const isNewOpen = ref(false);
const isCreating = ref(false);

//The one list of the radios; the backend gives the ones of the user only
const key = 'radios';
//What this page is called when it tells the player which radios it shows
const PLAYER_KEY = 'radios';
//The saved speakers, and the WS kind that says one changed
const SPEAKERS_KEY = 'radios-speakers';
const SPEAKERS_WS_KIND = 'devices';
//Where the speakers of no radio are; the place of a radio is its id
const FREE_PLACE = 'free';
const FREE_SHELL_CLASS = 'ov-shell-failed';

const { listing, rows } = useListing(key, 'radios', {});

const canManageSpeakers = computed(function () {
    return auth.can('settings.manage');
});
const { listing: speakersListing, rows: speakers, refresh: refreshSpeakers } = useListing(
    SPEAKERS_KEY,
    'devices',
    { sort: 'name' },
    canManageSpeakers
);
//The speaker being dragged: its id, the place it leaves, the one under the pointer, and the pointer; null when none
const drag = ref(null);
const movingSpeaker = ref(null);
const isMoveOpen = ref(false);
const { isBusy: isMovingSpeaker, run: runMoveSpeaker } = useBusyKeys();

//The playback of the radios shown, in one QUERY; a radio that comes in by scrolling is asked for alone. The WS says the
//rest
watch(function () {
    const ids = [];
    for (const radio of rows.value) {
        ids.push(radio.id);
    }
    return ids;
}, function (ids) {
    player.show(PLAYER_KEY, ids).catch(toasts.showError);
}, { immediate: true });

//The songs that are on, asked for with the ids, as the other pages do
const missingSongIds = computed(function () {
    const ids = [];
    for (const radio of rows.value) {
        const state = player.states[radio.id];
        if (state !== undefined && state.song_id !== null && songs.byId[state.song_id] === undefined) {
            ids.push(state.song_id);
        }
    }
    return ids;
});

watch(missingSongIds, async function (ids) {
    if (ids.length === 0) {
        return;
    }
    try {
        await songs.fetch(ids);
    } catch (error) {
        toasts.showError(error);
    }
}, { immediate: true });

//The speakers of each place: {[place]: [speaker]}
const speakersByPlace = computed(function () {
    const byPlace = { [FREE_PLACE]: [] };
    for (const speaker of speakers.value) {
        const place = getPlace(speaker);
        if (byPlace[place] === undefined) {
            byPlace[place] = [];
        }
        byPlace[place].push(speaker);
    }
    return byPlace;
});

//The speaker that is dragged; null too when it was removed meanwhile
const heldSpeaker = computed(function () {
    if (drag.value === null) {
        return null;
    }
    for (const speaker of speakers.value) {
        if (speaker.id === drag.value.id) {
            return speaker;
        }
    }
    return null;
});

//The shell of the radio it leaves
const heldShellClass = computed(function () {
    const radio = radios.byId[heldSpeaker.value.radio_id];
    if (radio === undefined) {
        return FREE_SHELL_CLASS;
    }
    return getRadioShellClass(radio);
});

onMounted(function () {
    ws.listen(SPEAKERS_WS_KIND, onSpeakersChange);
});

onBeforeUnmount(function () {
    player.hide(PLAYER_KEY);
    ws.unlisten(SPEAKERS_WS_KIND, onSpeakersChange);
});

function onSpeakersChange() {
    if (canManageSpeakers.value) {
        refreshSpeakers();
    }
}

function getPlace(speaker) {
    if (speaker.radio_id === null) {
        return FREE_PLACE;
    }
    return String(speaker.radio_id);
}

function getSpeakersOf(radio) {
    return speakersByPlace.value[String(radio.id)] ?? [];
}

function getCountText(radio) {
    const count = getSpeakersOf(radio).length;
    return t('radios.devices.count', { count: count }, count);
}

function isHeld(speaker) {
    return drag.value !== null && drag.value.id === speaker.id;
}

//While one is dragged: every place that can take it, and the one under the pointer
function getZoneClass(place) {
    if (heldSpeaker.value === null || drag.value.from === place) {
        return '';
    }
    return drag.value.over === place ? 'over' : 'can';
}

function findPlace(event) {
    const element = document.elementFromPoint(event.clientX, event.clientY);
    const zone = element === null ? null : element.closest('[data-drop]');
    return zone === null ? null : zone.getAttribute('data-drop');
}

//The grip keeps the pointer until it is released, wherever it goes
function grabSpeaker(speaker, event) {
    if (event.button !== 0) {
        return;
    }
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.value = {
        id: speaker.id,
        from: getPlace(speaker),
        over: getPlace(speaker),
        x: event.clientX,
        y: event.clientY
    };
}

function dragSpeaker(event) {
    if (drag.value === null) {
        return;
    }
    drag.value.over = findPlace(event);
    drag.value.x = event.clientX;
    drag.value.y = event.clientY;
}

function endDrag() {
    drag.value = null;
}

//Dropped where it was, or out of every place, it stays
function dropSpeaker(event) {
    if (drag.value === null) {
        return;
    }
    const speaker = heldSpeaker.value;
    const from = drag.value.from;
    const place = findPlace(event);
    endDrag();
    if (speaker === null || place === null || place === from) {
        return;
    }
    if (place === FREE_PLACE) {
        moveSpeaker(speaker, null);
        return;
    }
    moveSpeaker(speaker, radios.byId[Number(place)]);
}

function openMove(speaker) {
    movingSpeaker.value = speaker;
    isMoveOpen.value = true;
}

async function pickRadio(radio) {
    const isDone = await moveSpeaker(movingSpeaker.value, radio);
    if (isDone) {
        isMoveOpen.value = false;
    }
}

//To the radio, or to none with null; the server takes it out of the one it was in
async function moveSpeaker(speaker, radio) {
    const isDone = await runMoveSpeaker(speaker.id, async function () {
        await saveDeviceRadio(speaker.id, radio === null ? null : radio.id);
        await refreshSpeakers();
    });
    if (!isDone) {
        return false;
    }
    if (radio === null) {
        toasts.showSuccess(t('radios.devices.freed', { name: getSpeakerName(speaker) }));
    } else {
        toasts.showSuccess(t('radios.devices.moved', { name: getSpeakerName(speaker), radio: radio.name }));
    }
    return true;
}

//The radio is made with the name asked and its page opens
async function createRadio(name) {
    isCreating.value = true;
    let made = null;
    try {
        const saved = await radios.save([{ name: name }]);
        made = saved[0];
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isCreating.value = false;
    }
    isNewOpen.value = false;
    router.push({ name: 'radio', params: { id: made.id } });
}
</script>
