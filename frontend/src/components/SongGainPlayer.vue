<template>
    <div class="song-gain-player">
        <button
            type="button"
            class="btn btn-secondary btn-icon"
            :title="isPlaying ? t('app.gain.pause') : t('app.gain.play')"
            :aria-label="isPlaying ? t('app.gain.pause') : t('app.gain.play')"
            @click="togglePlayback"
        >
            <i class="fa-solid" :class="isPlaying ? 'fa-pause' : 'fa-play'" aria-hidden="true"></i>
        </button>
        <div class="song-gain-track">
            <span class="song-gain-title">{{ song.title }}</span>
            <span class="song-gain-artist">{{ artistText }}</span>
            <div class="song-gain-seek">
                <input
                    type="range"
                    min="0"
                    :max="duration"
                    step="0.1"
                    :value="position"
                    :aria-label="t('app.gain.position')"
                    @input="seekPosition"
                >
                <span class="song-gain-time">{{ formatDuration(position) }} / {{ formatDuration(duration) }}</span>
            </div>
            <p v-if="hasFailed" class="problem">{{ t('app.gain.loadFailed') }}</p>
        </div>
        <audio
            ref="audio"
            preload="metadata"
            :src="songFileUrl(song.id)"
            @play="onPlay"
            @pause="isPlaying = false"
            @timeupdate="readPosition"
            @durationchange="readDuration"
            @error="hasFailed = true"
        ></audio>
    </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { songFileUrl } from '../api/songs.js';
import { formatDuration, joinArtistNames } from '../songDisplay.js';
import { connectSongGain } from '../songGain.js';
import { useArtistsStore } from '../stores/library.js';

//One song of the volume dialog, with its own place and its own gain. It stays on one song: another one is another player
const props = defineProps({
    //The song as the songs store has it
    song: {
        type: Object,
        required: true
    },
    //The dB it sounds with; null is the file as it is
    gain: {
        type: [Number, String],
        default: null
    }
});
const emit = defineEmits(['play']);

const { t } = useI18n();
const artists = useArtistsStore();
const audio = ref(null);
const isPlaying = ref(false);
const position = ref(0);
const duration = ref(props.song.duration ?? 0);
const hasFailed = ref(false);
//The sound of the audio element, with the gain
let sound = null;

const artistText = computed(function () {
    return joinArtistNames(props.song, artists, t('app.library.unknownArtist'));
});

watch(function () {
    return props.gain;
}, function (gain) {
    sound.setSongGain(gain);
});

onMounted(function () {
    sound = connectSongGain(audio.value);
    sound.setSongGain(props.gain);
});

//A removed audio element would go on sounding
onBeforeUnmount(function () {
    audio.value.pause();
    sound.disconnectSound();
});

function startPlayback() {
    sound.resumeSound();
    audio.value.play().catch(updatePlaying);
}

function pausePlayback() {
    audio.value.pause();
}

function togglePlayback() {
    if (isPlaying.value) {
        pausePlayback();
    } else {
        startPlayback();
    }
}

function onPlay() {
    isPlaying.value = true;
    emit('play');
}

//A play cut short by a pause, or a file that does not load, which has its own event
function updatePlaying() {
    if (audio.value !== null) {
        isPlaying.value = !audio.value.paused;
    }
}

function seekPosition(event) {
    audio.value.currentTime = Number(event.target.value);
}

//The browser may send it once more after the player is gone, when the ref is empty already
function readPosition(event) {
    position.value = event.target.currentTime;
}

//The length the file says, else the one the song has
function readDuration(event) {
    if (Number.isFinite(event.target.duration)) {
        duration.value = event.target.duration;
    }
}

defineExpose({
    startPlayback,
    pausePlayback
});
</script>
