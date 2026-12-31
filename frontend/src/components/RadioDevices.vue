<template>
    <AppSheet
        class="radio-devices"
        :title="t('radios.devices.title')"
        icon="speaker"
        :shell-class="shellClass"
        :note="countText"
    >
        <div class="body">
            <p v-if="hereListing.total === 0" class="speaker-empty">{{ t('radios.devices.none') }}</p>
            <ul v-else class="spines">
                <SpeakerSpine
                    v-for="speaker in speakers"
                    :key="speaker.id"
                    :speaker="speaker"
                    :shell-class="shellClass"
                    :refresh="refreshAll"
                    :is-busy="isSavingRadio"
                    has-move
                    @move="openMove(speaker)"
                />
            </ul>
            <ListingScroll :listing-key="hereKey" is-inline />
        </div>
        <template #foot>
            <IconButton
                icon="plus"
                variant="primary"
                :label="t('radios.devices.bring')"
                :disabled="isSavingRadio"
                @click="openBring"
            />
        </template>
    </AppSheet>

    <SpeakerMoveDialog
        v-model="isMoveOpen"
        :speaker="movingSpeaker"
        :speakers="savedSpeakers"
        :is-busy="isSavingRadio"
        @pick="pickRadio"
    />

    <AppDialog v-model="isBringOpen" :title="bringTitle" class="speaker-dialog">
        <AppLoading v-if="freeListing.total === null && freeListing.error === null" />
        <StateMessage v-else-if="isBringEmpty" :text="t('radios.devices.noBring')" is-inline />
        <div v-else class="targets">
            <button
                v-for="option in bringOptions"
                :key="option.speaker.id"
                type="button"
                class="spine target"
                :class="option.shellClass"
                :disabled="isSavingRadio || !option.speaker.is_connected"
                @click="pickBringSpeaker(option.speaker)"
            >
                <span class="label">
                    <span class="title">{{ getSpeakerName(option.speaker) }}</span>
                    <span class="sub" :class="{ bad: !option.speaker.is_connected }">{{ option.sub }}</span>
                </span>
            </button>
        </div>
        <ListingScroll :listing-key="FREE_KEY" is-inline />
        <ListingScroll :listing-key="SAVED_KEY" is-inline />
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isBringOpen = false">
                {{ t('radios.cancel') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import AppLoading from './AppLoading.vue';
import AppSheet from './AppSheet.vue';
import IconButton from './IconButton.vue';
import ListingScroll from './ListingScroll.vue';
import SpeakerMoveDialog from './SpeakerMoveDialog.vue';
import SpeakerSpine from './SpeakerSpine.vue';
import StateMessage from './StateMessage.vue';
import { saveDeviceRadio } from '../api/devices.js';
import { useBusyRequest } from '../composables/useBusyRequest.js';
import { useListing } from '../composables/useListing.js';
import { buildSpeakerSubText, getRadioShellClass, getSpeakerName } from '../songDisplay.js';
import { useRadiosStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';
import { useWsStore } from '../stores/ws.js';

//The WS kind that says a speaker changed
const WS_KIND = 'devices';
//The shell of what sounds in no radio: the grey one of a song that failed
const FREE_SHELL_CLASS = 'ov-shell-failed';
//Every saved speaker, and the ones of them in no radio
const SAVED_KEY = 'devices-saved';
const FREE_KEY = 'devices-free';
const SAVED_QUERY = {
    sort: 'name'
};
const FREE_QUERY = {
    filters: {
        radio_id: null
    },
    sort: 'name'
};

//The speakers of a radio, for who manages them: its volume, where each one goes, and the ones that come to it. A
//speaker is in one radio only, so the server takes it out of the old one. The WS says when a speaker changes
const props = defineProps({
    //A radio of stores/library.js
    radio: {
        type: Object,
        required: true
    }
});

const { t } = useI18n();
const radios = useRadiosStore();
const toasts = useToastStore();
const ws = useWsStore();
const isMoveOpen = ref(false);
const isBringOpen = ref(false);
//The speaker the move dialog is for
const movingSpeaker = ref(null);
const { isBusy: isSavingRadio, run: runSaveRadio } = useBusyRequest();

const hereKey = computed(function () {
    return 'radio-devices:' + props.radio.id;
});

const hereQuery = computed(function () {
    return {
        filters: {
            radio_id: props.radio.id
        },
        sort: 'name'
    };
});

const { listing: hereListing, rows: speakers, refresh: refreshHere } = useListing(hereKey, 'devices', hereQuery);
const { listing: savedListing, rows: savedSpeakers, refresh: refreshSaved } = useListing(
    SAVED_KEY,
    'devices',
    SAVED_QUERY
);
const { listing: freeListing, rows: freeSpeakers, refresh: refreshFree } = useListing(
    FREE_KEY,
    'devices',
    FREE_QUERY,
    isBringOpen
);

const shellClass = computed(function () {
    return getRadioShellClass(props.radio);
});

const countText = computed(function () {
    const total = hereListing.value.total ?? 0;
    return t('radios.devices.count', { count: total }, total);
});

const bringTitle = computed(function () {
    return t('radios.devices.bringTitle', { name: props.radio.name });
});

//The radios that hold the speakers of the bring dialog and that the store does not have yet
const missingRadioIds = computed(function () {
    const ids = [];
    if (!isBringOpen.value) {
        return ids;
    }
    for (const speaker of savedSpeakers.value) {
        const isInOther = speaker.radio_id !== null && speaker.radio_id !== props.radio.id;
        if (isInOther && radios.byId[speaker.radio_id] === undefined && !ids.includes(speaker.radio_id)) {
            ids.push(speaker.radio_id);
        }
    }
    return ids;
});

//The free speakers first, then the ones another radio would lose; the ones of this radio are not offered
const bringOptions = computed(function () {
    const options = [];
    for (const speaker of freeSpeakers.value) {
        options.push(buildBringOption(speaker, null, FREE_SHELL_CLASS));
    }
    for (const speaker of savedSpeakers.value) {
        const isInOther = speaker.radio_id !== null && speaker.radio_id !== props.radio.id;
        if (isInOther && radios.byId[speaker.radio_id] !== undefined) {
            const holder = radios.byId[speaker.radio_id];
            options.push(buildBringOption(speaker, holder, getRadioShellClass(holder)));
        }
    }
    return options;
});

//Nothing to offer once both lists were read to their end
const isBringEmpty = computed(function () {
    const isFreeRead = freeListing.value.total !== null && freeListing.value.cursor === null;
    const isSavedRead = savedListing.value.cursor === null;
    return bringOptions.value.length === 0 && isFreeRead && isSavedRead;
});

watch(missingRadioIds, readMissingRadios);

onMounted(function () {
    ws.listen(WS_KIND, onDevicesChange);
});

onBeforeUnmount(function () {
    ws.unlisten(WS_KIND, onDevicesChange);
});

function onDevicesChange() {
    refreshAll();
}

//The lists that are open read again
async function refreshAll() {
    await refreshHere();
    await refreshSaved();
    if (isBringOpen.value) {
        await refreshFree();
    }
}

async function readMissingRadios(ids) {
    if (ids.length === 0) {
        return;
    }
    try {
        await radios.fetch(ids);
    } catch (error) {
        toasts.showError(error);
    }
}

//Where it is now; one that is not connected cannot be brought, and says only that
function buildBringOption(speaker, holder, optionShellClass) {
    let sub = t('radios.devices.free');
    if (holder !== null) {
        sub = t('radios.devices.inRadio', { name: holder.name });
    }
    if (!speaker.is_connected) {
        sub = t('radio.settings.devices.disconnected');
    }
    return {
        speaker: speaker,
        shellClass: optionShellClass,
        sub: buildSpeakerSubText(speaker, sub)
    };
}

function openMove(speaker) {
    movingSpeaker.value = speaker;
    isMoveOpen.value = true;
}

function openBring() {
    isBringOpen.value = true;
}

//null is no radio
function pickRadio(other) {
    const name = getSpeakerName(movingSpeaker.value);
    if (other === null) {
        sendRadio(movingSpeaker.value, null, t('radios.devices.freed', { name: name }));
        return;
    }
    sendRadio(movingSpeaker.value, other.id, t('radios.devices.moved', { name: name, radio: other.name }));
}

function pickBringSpeaker(speaker) {
    const text = t('radios.devices.moved', { name: getSpeakerName(speaker), radio: props.radio.name });
    sendRadio(speaker, props.radio.id, text);
}

//The speaker goes to the radio, or to none with null; a failure leaves the dialog open and the toast says why
async function sendRadio(speaker, radioId, text) {
    const isDone = await runSaveRadio(async function () {
        await saveDeviceRadio(speaker.id, radioId);
        await refreshAll();
    });
    if (isDone) {
        toasts.showSuccess(text);
        isMoveOpen.value = false;
        isBringOpen.value = false;
    }
}
</script>
