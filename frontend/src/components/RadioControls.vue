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
            :is-playing="showsPause"
            :play-text="isBlocked ? t('radios.player.blocked') : t('radios.player.play')"
            :pause-text="t('radios.player.pause')"
            :previous-text="t('radios.player.previous')"
            :next-text="t('radios.player.next')"
            :is-move-disabled="!radio.can_edit || !hasSong"
            :is-play-disabled="!canPress"
            :is-blocked="isBlocked"
            @previous="player.previous(radio.id)"
            @toggle="onToggle"
            @next="player.next(radio.id)"
        />
    </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import DialSlider from './form/DialSlider.vue';
import PlayerKeys from './PlayerKeys.vue';
import { formatDuration, getPlaybackPosition } from '../songDisplay.js';
import { usePlayerStore } from '../stores/player.js';

//The dial moves by a timer, not by the events of an audio
const TICK_MS = 250;

//The dial and the keys of a radio. It has no audio: the page that has one says the time of the file and whether the
//browser blocked the sound, and hears the press of the play key before anything else happens. The keys are for the
//editors of the radio; the rest only see where it goes
const props = defineProps({
    //A radio of stores/library.js
    radio: { type: Object, required: true },
    //Its queue has no songs
    isQueueEmpty: { type: Boolean, required: true },
    //The browser refused to start the sound of the page: the play key says so and any click unlocks it
    isBlocked: { type: Boolean, default: false },
    //The time of the file while it sounds in this page; null when no audio of this page plays
    audioTime: { type: Number, default: null }
});
//press goes out in the click of the play key, before it asks the server anything
const emit = defineEmits(['press']);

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

//Only a song that sounds without an audio of this page moves by itself, with the clock
const isMoving = computed(function () {
    return isSounding.value && props.audioTime === null;
});

//The time of the file while it sounds in this page; else the position of the server plus what passed since it was read
const shownPosition = computed(function () {
    if (draggedPosition.value !== null) {
        return draggedPosition.value;
    }
    if (!hasSong.value) {
        return 0;
    }
    if (props.audioTime !== null) {
        return Math.min(props.audioTime, duration.value);
    }
    return Math.min(getPlaybackPosition(state.value, now.value), duration.value);
});

//The play key is for the editors; a blocked sound is unlocked by anyone, as it asks the server nothing
const canPress = computed(function () {
    return props.isBlocked || (props.radio.can_edit && !props.isQueueEmpty);
});

const showsPause = computed(function () {
    return isSounding.value && !props.isBlocked;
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

//A blocked sound is unlocked by this click, without asking the server; otherwise it pauses what sounds, or plays
function onToggle() {
    emit('press');
    if (props.isBlocked) {
        return;
    }
    if (isSounding.value) {
        player.pause(props.radio.id);
        return;
    }
    player.play(props.radio.id);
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
