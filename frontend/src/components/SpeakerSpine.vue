<template>
    <li class="spine speaker-spine" :class="[shellClass, { held: isHeld, 'has-grip': hasGrip, 'has-move': hasMove }]">
        <button
            v-if="hasGrip"
            type="button"
            class="btn btn-secondary grip"
            :aria-label="t('radios.devices.grab', { name: speakerName })"
            :disabled="isLocked"
            @pointerdown="emit('grab', $event)"
            @pointermove="emit('drag', $event)"
            @pointerup="emit('drop', $event)"
            @pointercancel="emit('cancel')"
        >
            <svg viewBox="0 0 16 24" fill="currentColor" aria-hidden="true">
                <path :d="GRIP_PATH"></path>
            </svg>
        </button>
        <span class="label">
            <span class="title">{{ speakerName }}</span>
            <span class="sub" :class="{ bad: isBad }">{{ subText }}</span>
        </span>
        <button
            v-if="hasMove"
            type="button"
            class="btn btn-secondary"
            :aria-label="t('radios.devices.moveOf', { name: speakerName })"
            :disabled="isLocked"
            @click="emit('move')"
        >
            {{ t('radios.devices.move') }}
        </button>
        <DialSlider
            v-if="speaker.is_connected"
            class="volume"
            :model-value="shownVolume"
            :max="MAXIMUM_VOLUME"
            :disabled="isSavingVolume"
            :aria-label="t('radios.devices.volume', { name: speakerName })"
            :title="isVolumeKnown ? null : t('radios.devices.volumeUnknown')"
            :end-text="volumeText"
            @update:model-value="onVolumeInput"
            @change="onVolumeRelease"
        />
    </li>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import DialSlider from './form/DialSlider.vue';
import { saveDeviceVolume } from '../api/devices.js';
import { useBusyRequest } from '../composables/useBusyRequest.js';
import { buildSpeakerSubText, getSpeakerName } from '../songDisplay.js';

const MAXIMUM_VOLUME = 100;
//What the number of a volume that is not known yet shows
const NO_VOLUME_TEXT = '--';
//Two columns of three dots
const GRIP_PATH = 'M3 4h3v3H3zM10 4h3v3h-3zM3 11h3v3H3zM10 11h3v3h-3zM3 18h3v3H3zM10 18h3v3h-3z';

//A speaker as a spine of the shell of its radio: the grip that drags it, its name, the key that moves it and its
//volume. One that is not connected can do nothing until it comes back
const props = defineProps({
    //A DeviceResource of the API
    speaker: {
        type: Object,
        required: true
    },
    shellClass: {
        type: String,
        required: true
    },
    //Reads the speakers again once a volume is saved
    refresh: {
        type: Function,
        required: true
    },
    hasGrip: {
        type: Boolean,
        default: false
    },
    //The key that moves it with a dialog, for where it has no grip to drag it
    hasMove: {
        type: Boolean,
        default: false
    },
    //It is being dragged
    isHeld: {
        type: Boolean,
        default: false
    },
    //Its new radio is being saved
    isBusy: {
        type: Boolean,
        default: false
    }
});
//grab, drag and drop carry the event of the pointer
const emit = defineEmits(['grab', 'drag', 'drop', 'cancel', 'move']);

const { t } = useI18n();
//The volume while the dial is dragged or saved; null when neither
const draggedVolume = ref(null);
const { isBusy: isSavingVolume, run: runSaveVolume } = useBusyRequest();

const speakerName = computed(function () {
    return getSpeakerName(props.speaker);
});

const isLocked = computed(function () {
    return props.isBusy || !props.speaker.is_connected;
});

//What the speaker is doing; one that is not connected says so whatever its state is, and one that says nothing of it
//is only in the network
const stateText = computed(function () {
    if (!props.speaker.is_connected) {
        return t('radios.devices.states.disconnected');
    }
    if (props.speaker.state === null) {
        return t('radios.devices.states.network');
    }
    return t('radios.devices.states.' + props.speaker.state);
});

const subText = computed(function () {
    return buildSpeakerSubText(props.speaker, stateText.value);
});

//Not connected, or used by something else: it cannot sound
const isBad = computed(function () {
    return !props.speaker.is_connected || props.speaker.state === 'busy';
});

const isVolumeKnown = computed(function () {
    return draggedVolume.value !== null || props.speaker.volume !== null;
});

//One that is not known yet rests at 0 and can be set
const shownVolume = computed(function () {
    return draggedVolume.value ?? props.speaker.volume ?? 0;
});

const volumeText = computed(function () {
    if (!isVolumeKnown.value) {
        return NO_VOLUME_TEXT;
    }
    return String(shownVolume.value);
});

function onVolumeInput(volume) {
    draggedVolume.value = volume;
}

//Released: the volume is saved once; the dial then shows what the server has, which is the old volume if it failed
async function onVolumeRelease(volume) {
    draggedVolume.value = volume;
    await runSaveVolume(async function () {
        await saveDeviceVolume(props.speaker.id, volume);
        await props.refresh();
    });
    draggedVolume.value = null;
}
</script>
