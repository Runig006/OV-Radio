<template>
    <AppSheet
        v-if="hasSavedSpeakers"
        class="radio-devices"
        :title="t('radios.devices.title')"
        icon="speaker"
        :shell-class="shellClass"
        :note="countText"
    >
        <div class="body">
            <StateMessage
                v-if="hereListing.total === 0"
                :text="t('radios.devices.none')"
                is-inline
            />
            <ul v-else class="spines">
                <li v-for="speaker in speakers" :key="speaker.id" class="spine" :class="shellClass">
                    <span class="label">
                        <span class="title">{{ speaker.name }}</span>
                        <span class="sub" :class="{ bad: !speaker.is_connected }">
                            {{ getConnectionText(speaker) }}
                        </span>
                    </span>
                    <IconButton
                        icon="right-left"
                        :label="t('radios.devices.move')"
                        :disabled="isSavingRadio"
                        @click="openMove(speaker)"
                    />
                    <DialSlider
                        class="volume"
                        :model-value="getShownVolume(speaker)"
                        :max="MAXIMUM_VOLUME"
                        :disabled="isSavingVolume(speaker.id)"
                        :aria-label="t('radios.devices.volume', { name: speaker.name })"
                        :title="isVolumeKnown(speaker) ? null : t('radios.devices.volumeUnknown')"
                        :end-text="getVolumeText(speaker)"
                        @update:model-value="onVolumeInput(speaker, $event)"
                        @change="onVolumeRelease(speaker, $event)"
                    />
                </li>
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

    <AppDialog v-model="isMoveOpen" :title="moveTitle" class="radio-devices-dialog">
        <div class="targets">
            <button
                type="button"
                class="spine target"
                :class="FREE_SHELL_CLASS"
                :disabled="isSavingRadio"
                @click="pickNoRadio"
            >
                <span class="label">
                    <span class="title">{{ t('radios.devices.noRadio') }}</span>
                    <span class="sub">{{ t('radios.devices.noRadioHint') }}</span>
                </span>
            </button>
            <button
                v-for="other in otherRadios"
                :key="other.id"
                type="button"
                class="spine target"
                :class="getRadioShellClass(other)"
                :disabled="isSavingRadio"
                @click="pickRadio(other)"
            >
                <span class="label">
                    <span class="title">{{ other.name }}</span>
                </span>
            </button>
        </div>
        <ListingScroll :listing-key="MOVE_RADIOS_KEY" is-inline />
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="isMoveOpen = false">
                {{ t('radios.cancel') }}
            </button>
        </template>
    </AppDialog>

    <AppDialog v-model="isBringOpen" :title="bringTitle" class="radio-devices-dialog">
        <AppLoading v-if="freeListing.total === null && freeListing.error === null" />
        <StateMessage v-else-if="isBringEmpty" :text="t('radios.devices.noBring')" is-inline />
        <div v-else class="targets">
            <button
                v-for="option in bringOptions"
                :key="option.speaker.id"
                type="button"
                class="spine target"
                :class="option.shellClass"
                :disabled="isSavingRadio"
                @click="pickBringSpeaker(option.speaker)"
            >
                <span class="label">
                    <span class="title">{{ option.speaker.name }}</span>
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
import StateMessage from './StateMessage.vue';
import DialSlider from './form/DialSlider.vue';
import { saveDeviceRadio, saveDeviceVolume } from '../api/devices.js';
import { useBusyKeys, useBusyRequest } from '../composables/useBusyRequest.js';
import { useListing } from '../composables/useListing.js';
import { getRadioShellClass } from '../songDisplay.js';
import { useRadiosStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';
import { useWsStore } from '../stores/ws.js';

//The WS kind that says a speaker changed
const WS_KIND = 'devices';
const MAXIMUM_VOLUME = 100;
//What the number of a volume that is not known yet shows
const NO_VOLUME_TEXT = '--';
//The shell of what sounds in no radio: the grey one of a song that failed
const FREE_SHELL_CLASS = 'ov-shell-failed';
//Every saved speaker, and the ones of them in no radio
const SAVED_KEY = 'devices-saved';
const FREE_KEY = 'devices-free';
//The radios a speaker can move to
const MOVE_RADIOS_KEY = 'devices-move-radios';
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
//The volume of each speaker whose dial is being dragged or is being saved: {[id]: volume}
const draggedVolumes = ref({});
const { isBusy: isSavingRadio, run: runSaveRadio } = useBusyRequest();
const { isBusy: isSavingVolume, run: runSaveVolume } = useBusyKeys();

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
const { rows: allRadios } = useListing(MOVE_RADIOS_KEY, 'radios', {}, isMoveOpen);

//The sheet shows only when some speaker is saved
const hasSavedSpeakers = computed(function () {
    return savedListing.value.total !== null && savedListing.value.total > 0;
});

const shellClass = computed(function () {
    return getRadioShellClass(props.radio);
});

const countText = computed(function () {
    const total = hereListing.value.total ?? 0;
    return t('radios.devices.count', { count: total }, total);
});

//The other radios, in the order of the server
const otherRadios = computed(function () {
    const others = [];
    for (const other of allRadios.value) {
        if (other.id !== props.radio.id) {
            others.push(other);
        }
    }
    return others;
});

const moveTitle = computed(function () {
    if (movingSpeaker.value === null) {
        return '';
    }
    return t('radios.devices.moveTitle', { name: movingSpeaker.value.name });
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

function getConnectionText(speaker) {
    if (speaker.is_connected) {
        return t('radio.settings.devices.connected');
    }
    return t('radio.settings.devices.disconnected');
}

function buildBringOption(speaker, holder, optionShellClass) {
    const parts = [];
    if (!speaker.is_connected) {
        parts.push(t('radio.settings.devices.disconnected'));
    }
    if (holder === null) {
        parts.push(t('radios.devices.free'));
    } else {
        parts.push(t('radios.devices.inRadio', { name: holder.name }));
    }
    return {
        speaker: speaker,
        shellClass: optionShellClass,
        sub: parts.join(' · ')
    };
}

//The dial shows the volume the speaker has; one that is not known yet rests at 0 and can be set
function getShownVolume(speaker) {
    const dragged = draggedVolumes.value[speaker.id];
    if (dragged !== undefined) {
        return dragged;
    }
    if (speaker.volume === null) {
        return 0;
    }
    return speaker.volume;
}

function isVolumeKnown(speaker) {
    return speaker.volume !== null || draggedVolumes.value[speaker.id] !== undefined;
}

function getVolumeText(speaker) {
    if (!isVolumeKnown(speaker)) {
        return NO_VOLUME_TEXT;
    }
    return String(getShownVolume(speaker));
}

function onVolumeInput(speaker, volume) {
    draggedVolumes.value[speaker.id] = volume;
}

//Released: the volume is saved once; the dial then shows what the server has, which is the old volume if it failed
async function onVolumeRelease(speaker, volume) {
    draggedVolumes.value[speaker.id] = volume;
    await runSaveVolume(speaker.id, async function () {
        await saveDeviceVolume(speaker.id, volume);
        await refreshAll();
    });
    delete draggedVolumes.value[speaker.id];
}

function openMove(speaker) {
    movingSpeaker.value = speaker;
    isMoveOpen.value = true;
}

function openBring() {
    isBringOpen.value = true;
}

function pickRadio(other) {
    const text = t('radios.devices.moved', { name: movingSpeaker.value.name, radio: other.name });
    sendRadio(movingSpeaker.value, other.id, text);
}

function pickNoRadio() {
    const text = t('radios.devices.freed', { name: movingSpeaker.value.name });
    sendRadio(movingSpeaker.value, null, text);
}

function pickBringSpeaker(speaker) {
    const text = t('radios.devices.moved', { name: speaker.name, radio: props.radio.name });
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
