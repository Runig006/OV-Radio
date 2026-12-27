<template>
    <AppDialog
        :model-value="modelValue"
        class="song-cut-dialog"
        :title="t('app.cut.title', { title: song.title })"
        @update:model-value="setOpen"
    >
        <p>{{ t('app.cut.text') }}</p>
        <div ref="waveform" class="song-cut-waveform"></div>
        <p v-if="loadError !== null" class="problem">{{ loadError }}</p>
        <AppLoading v-else-if="!isReady" :text="t('app.cut.loading')" />
        <template v-else>
            <input
                class="song-cut-seek"
                type="range"
                min="0"
                :max="duration"
                step="0.1"
                :value="position"
                :aria-label="t('app.cut.position')"
                @input="seek"
            >
            <div class="song-cut-bar">
                <span class="song-cut-times">{{ formatTime(position) }} / {{ formatTime(duration) }}</span>
                <span class="song-cut-buttons">
                    <button type="button" class="btn btn-secondary" @click="setStartHere">
                        <i class="fa-solid fa-backward-step" aria-hidden="true"></i> {{ t('app.cut.startHere') }}
                    </button>
                    <button v-if="!isPlaying" type="button" class="btn btn-secondary" @click="playHere">
                        <i class="fa-solid fa-play" aria-hidden="true"></i> {{ t('app.cut.playHere') }}
                    </button>
                    <button v-else type="button" class="btn btn-secondary" @click="stopPlaying">
                        <i class="fa-solid fa-stop" aria-hidden="true"></i> {{ t('app.cut.stop') }}
                    </button>
                    <button type="button" class="btn btn-secondary" @click="setEndHere">
                        {{ t('app.cut.endHere') }} <i class="fa-solid fa-forward-step" aria-hidden="true"></i>
                    </button>
                </span>
            </div>
            <div class="song-cut-bar">
                <span class="song-cut-times">
                    {{ t('app.cut.range', { start: formatTime(start), end: formatTime(end), length: formatTime(end - start) }) }}
                </span>
                <button type="button" class="btn btn-secondary" :disabled="isPlaying" @click="playRegion">
                    <i class="fa-solid fa-play" aria-hidden="true"></i> {{ t('app.cut.play') }}
                </button>
            </div>
        </template>
        <p v-if="sendError !== null" class="problem">{{ getApiErrorText(sendError) }}</p>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('app.cut.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-danger"
                :class="{ loading: isSending }"
                :disabled="!canCut"
                @click="sendCut"
            >
                <i class="fa-solid fa-scissors" aria-hidden="true"></i> {{ t('app.cut.confirm') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import WaveSurfer from 'wavesurfer.js';
import RegionsPlugin from 'wavesurfer.js/dist/plugins/regions.esm.js';
import AppDialog from './AppDialog.vue';
import { cutSongFile, songFileUrl } from '../api/songs.js';
import { getApiErrorText } from '../errorTexts.js';
import AppLoading from './AppLoading.vue';

//Opus is cut on its packets, of 20 ms: a smaller change is no cut
const PACKET_SECONDS = 0.02;

const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The song whose file is cut
    song: {
        type: Object,
        required: true
    }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const waveform = ref(null);
//The waveform and the part that stays; both exist only while the dialog is open
let surfer = null;
let region = null;
const isReady = ref(false);
const loadError = ref(null);
const duration = ref(0);
const start = ref(0);
const end = ref(0);
//Where the cursor is, in seconds: the slider and the waveform move it, and playing starts from it
const position = ref(0);
const isPlaying = ref(false);
const isSending = ref(false);
const sendError = ref(null);

//Something to cut: the part that stays is not the whole song
const canCut = computed(function () {
    if (!isReady.value || isSending.value) {
        return false;
    }
    return start.value > PACKET_SECONDS || end.value < duration.value - PACKET_SECONDS;
});

//The waveform is read each time it opens, and goes when it closes
watch(function () {
    return props.modelValue;
}, async function (isOpen) {
    if (!isOpen) {
        destroyWaveform();
        return;
    }
    await nextTick();
    createWaveform();
});

onBeforeUnmount(destroyWaveform);

function setOpen(value) {
    emit('update:modelValue', value);
}

//The browser reads the file through the backend and draws it; the colours are the ones of the theme
function createWaveform() {
    destroyWaveform();
    isReady.value = false;
    loadError.value = null;
    sendError.value = null;
    const style = getComputedStyle(waveform.value);
    const regions = RegionsPlugin.create();
    surfer = WaveSurfer.create({
        container: waveform.value,
        url: songFileUrl(props.song.id),
        height: 96,
        waveColor: style.getPropertyValue('--ov-muted').trim(),
        progressColor: style.getPropertyValue('--ov-lcd').trim(),
        cursorColor: style.getPropertyValue('--ov-ink').trim(),
        plugins: [regions]
    });
    surfer.on('decode', function (seconds) {
        duration.value = seconds;
        region = regions.addRegion({
            start: 0,
            end: seconds,
            drag: false,
            resize: true,
            color: 'rgba(255, 255, 255, 0.15)'
        });
        readRegion();
        isReady.value = true;
    });
    surfer.on('error', function (error) {
        loadError.value = t('app.cut.loadError', { error: String(error) });
    });
    surfer.on('play', function () {
        isPlaying.value = true;
    });
    surfer.on('pause', function () {
        isPlaying.value = false;
    });
    surfer.on('timeupdate', function (seconds) {
        position.value = seconds;
    });
    regions.on('region-update', readRegion);
    regions.on('region-updated', readRegion);
}

function destroyWaveform() {
    if (surfer !== null) {
        surfer.destroy();
    }
    surfer = null;
    region = null;
    isPlaying.value = false;
    position.value = 0;
}

function readRegion() {
    start.value = region.start;
    end.value = region.end;
}

//The slider moves the cursor; while it plays, it goes on from there
function seek(event) {
    surfer.setTime(Number(event.target.value));
}

//Plays from the cursor to the end of the song
function playHere() {
    surfer.play();
}

//The part that stays begins or ends at the cursor; an edge past the other one is not moved
function setStartHere() {
    if (position.value >= end.value - PACKET_SECONDS) {
        return;
    }
    region.setOptions({ start: position.value });
    readRegion();
}

function setEndHere() {
    if (position.value <= start.value + PACKET_SECONDS) {
        return;
    }
    region.setOptions({ end: position.value });
    readRegion();
}

//Plays the part that stays, and stops at its end
function playRegion() {
    region.play(true);
}

function stopPlaying() {
    surfer.pause();
}

//The file is cut and the dialog closes; the song comes back measured again through the changes of the backend
async function sendCut() {
    isSending.value = true;
    sendError.value = null;
    surfer.pause();
    try {
        await cutSongFile(props.song.id, Math.round(start.value * 1000), Math.round(end.value * 1000));
    } catch (error) {
        sendError.value = error;
        return;
    } finally {
        isSending.value = false;
    }
    setOpen(false);
}

//Minutes, seconds and tenths: 1:05.3
function formatTime(seconds) {
    const minutes = Math.floor(seconds / 60);
    const rest = (seconds - minutes * 60).toFixed(1).padStart(4, '0');
    return minutes + ':' + rest;
}
</script>
