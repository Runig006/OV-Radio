<template>
    <div class="radio-controls">
        <!-- The dial sends the position only when it is released -->
        <DialSlider
            class="seek"
            :model-value="shownPosition"
            :max="duration"
            :disabled="!radio.can_edit || !hasSong"
            :aria-label="t('radios.player.seek')"
            :start-text="formatDuration(shownPosition)"
            :end-text="formatDuration(duration)"
            @update:model-value="onSeekInput"
            @change="onSeekRelease"
        />
        <PlayerKeys
            class="transport"
            :is-playing="isSounding"
            :play-text="t('radios.player.play')"
            :pause-text="t('radios.player.pause')"
            :previous-text="t('radios.player.previous')"
            :next-text="t('radios.player.next')"
            :is-move-disabled="!radio.can_edit || !hasSong"
            :is-play-disabled="!canPress"
            @previous="player.previous(radio.id)"
            @toggle="onToggle"
            @next="player.next(radio.id)"
        />
        <!-- Anyone who sees the radio can hear it here: one radio at a time -->
        <IconButton
            class="listen"
            icon="headphones"
            :label="isListening ? t('radios.player.stopListening') : t('radios.player.listen')"
            @click="onListenToggle"
        />
    </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import DialSlider from './form/DialSlider.vue';
import IconButton from './IconButton.vue';
import PlayerKeys from './PlayerKeys.vue';
import { formatDuration, getPlaybackPosition } from '../songDisplay.js';
import { usePlayerStore } from '../stores/player.js';

//The dial moves by a timer, not by the events of an audio
const TICK_MS = 250;

//The dial and the keys of a radio. It has no audio: the one of the app (components/RadioListener.vue) plays the radio
//this browser listens to, and the listen key says which. The keys of the song are for the editors of the radio; the
//rest only see where it goes and can listen to it
const props = defineProps({
    //A radio of stores/library.js
    radio: { type: Object, required: true },
    //Its queue has no songs
    isQueueEmpty: { type: Boolean, required: true }
});

const { t } = useI18n();
const player = usePlayerStore();
//The second the dial is at while it is being dragged; null the rest of the time
const draggedPosition = ref(null);
//The clock of the timer
const now = ref(performance.now());
let timer = null;

//Its playback as the server last said it; undefined until the first answer
const state = computed(function () {
    return player.states[props.radio.id];
});

const hasSong = computed(function () {
    return state.value !== undefined && state.value.song_id !== null;
});

const isSounding = computed(function () {
    return hasSong.value && !state.value.is_paused;
});

const duration = computed(function () {
    if (!hasSong.value || state.value.duration === null) {
        return 0;
    }
    return state.value.duration;
});

//This browser listens to this radio
const isListening = computed(function () {
    return player.listeningRadioId === props.radio.id;
});

//It listens to it and the radio sounds: the time of the file says where it is
const isHeard = computed(function () {
    return isListening.value && isSounding.value;
});

//Only a song that sounds and is not heard here moves by itself, with the clock
const isMoving = computed(function () {
    return isSounding.value && !isHeard.value;
});

//The time of the file while it is heard here; else the position of the server plus what passed since it was read
const shownPosition = computed(function () {
    if (draggedPosition.value !== null) {
        return draggedPosition.value;
    }
    if (!hasSong.value) {
        return 0;
    }
    if (isHeard.value) {
        return Math.min(player.listeningTime, duration.value);
    }
    return Math.min(getPlaybackPosition(state.value, now.value), duration.value);
});

//The play key is for the editors
const canPress = computed(function () {
    return props.radio.can_edit && !props.isQueueEmpty;
});

//A new state is read at its own moment, not at the one of the last tick
watch(state, function () {
    now.value = performance.now();
});

//The timer lives only while the dial moves
watch(isMoving, function (moves) {
    clearInterval(timer);
    timer = null;
    if (moves) {
        now.value = performance.now();
        timer = setInterval(tick, TICK_MS);
    }
}, { immediate: true });

onBeforeUnmount(function () {
    clearInterval(timer);
});

function tick() {
    now.value = performance.now();
}

//It pauses what sounds, or plays
function onToggle() {
    if (isSounding.value) {
        player.pause(props.radio.id);
        return;
    }
    player.play(props.radio.id);
}

//This radio is the one this browser listens to, or it stops listening to it
function onListenToggle() {
    if (isListening.value) {
        player.stopListening();
        return;
    }
    player.startListening(props.radio.id);
}

function onSeekInput(position) {
    draggedPosition.value = position;
}

//Released: the position goes to the server, and the dial follows the answer
async function onSeekRelease(position) {
    draggedPosition.value = position;
    await player.seek(props.radio.id, position);
    draggedPosition.value = null;
}
</script>
