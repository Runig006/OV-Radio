<template>
    <!-- The only sound of the app: it plays the radio this browser listens to, in whatever page is open -->
    <audio
        ref="audio"
        preload="auto"
        @playing="onAudioPlaying"
        @pause="onAudioStopped"
        @ended="onAudioStopped"
        @error="reportError"
    ></audio>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useSongAudio } from '../composables/useSongAudio.js';
import { songFileUrl } from '../api/songs.js';
import { getPlaybackPosition } from '../songDisplay.js';
import { useSongsStore } from '../stores/library.js';
import { usePlayerStore } from '../stores/player.js';
import { useToastStore } from '../stores/toasts.js';

//The time of the file may be this far from the one of the server before it is corrected
const MAX_DRIFT_SECONDS = 1.5;
//The time of the file is read by a timer, not by the events of the audio
const TICK_MS = 250;
//The browser refused to start the sound
const REFUSED_ERROR = 'NotAllowedError';

//The one audio element of the app, mounted while there is a session. It plays the radio this browser listens to (the
//store says which, and it is none until a key asks for it) and goes on when the user leaves the radio page. The sound
//follows the state of the server (song, place, paused or not) and never goes on to the next song by itself
const { t } = useI18n();
const player = usePlayerStore();
const songs = useSongsStore();
const toasts = useToastStore();
const audio = ref(null);
const isAudioPlaying = ref(false);
//The song whose file the audio element has
let loadedSongId = null;
let timer = null;

//The state of the radio this browser listens to; undefined while it listens to none or the state is not read yet
const state = computed(function () {
    if (player.listeningRadioId === null) {
        return undefined;
    }
    return player.states[player.listeningRadioId];
});

const hasSong = computed(function () {
    return state.value !== undefined && state.value.song_id !== null;
});

//The song that is on, once the store has it
const song = computed(function () {
    if (!hasSong.value) {
        return undefined;
    }
    return songs.byId[state.value.song_id];
});

//The song that is on may be further down the queue than what is loaded: it is asked for by itself
watch(function () {
    if (hasSong.value && songs.byId[state.value.song_id] === undefined) {
        return state.value.song_id;
    }
    return null;
}, async function (songId) {
    if (songId === null) {
        return;
    }
    try {
        await songs.fetch([songId]);
    } catch (error) {
        toasts.showError(error);
    }
}, { immediate: true });

//The gain of the song that is on; null while the store does not have the song, or when nobody measured it
const songGain = computed(function () {
    if (song.value === undefined) {
        return null;
    }
    return song.value.replaygain_track_gain;
});

//Every state the server gives (a change of anybody, or the answer of a key) sets the sound again
watch(state, syncAudio);

const { play } = useSongAudio(audio, songGain);

//The timer lives only while the audio plays here
watch(isAudioPlaying, function (isPlaying) {
    clearInterval(timer);
    timer = null;
    if (isPlaying) {
        tick();
        timer = setInterval(tick, TICK_MS);
    }
});

//The sound goes with the component, and the store must not say that it listens
onBeforeUnmount(function () {
    clearInterval(timer);
    player.stopListening();
});

function tick() {
    player.listeningTime = audio.value.currentTime;
}

//The audio takes the song and the place of the state, and plays or pauses as it says
function syncAudio() {
    if (!hasSong.value) {
        silence();
        return;
    }
    const target = getPlaybackPosition(state.value, performance.now());
    if (loadedSongId !== state.value.song_id) {
        loadedSongId = state.value.song_id;
        audio.value.src = songFileUrl(state.value.song_id);
        audio.value.currentTime = target;
        player.listeningTime = target;
    } else if (Math.abs(audio.value.currentTime - target) > MAX_DRIFT_SECONDS) {
        audio.value.currentTime = target;
    }
    if (state.value.is_paused) {
        audio.value.pause();
        return;
    }
    play().catch(onPlayRefused);
}

//A file that fails has its own event, and a play cut by the next song is no error: only the refusal of the browser
//is told
function onPlayRefused(error) {
    if (error.name === REFUSED_ERROR) {
        toasts.showError(error);
    }
}

//Nothing sounds: the file goes away
function silence() {
    if (loadedSongId === null) {
        return;
    }
    audio.value.pause();
    audio.value.removeAttribute('src');
    audio.value.load();
    loadedSongId = null;
    isAudioPlaying.value = false;
    player.listeningTime = 0;
}

function onAudioPlaying() {
    isAudioPlaying.value = true;
}

function onAudioStopped() {
    isAudioPlaying.value = false;
}

function reportError() {
    if (audio.value.getAttribute('src') === null) {
        return;
    }
    toasts.showError(new Error(t('radios.player.loadFailed')));
}
</script>
