<template>
    <AppSheet
        class="radio-player"
        :title="isPaused ? t('radios.player.paused') : t('radios.player.title')"
        icon="radio"
        :shell-class="shellClass"
        :note="countText"
    >
        <div class="player">
            <div class="player-disc" aria-hidden="true">
                <MiniDisc v-if="song !== undefined" :song="song" :spinning="isSounding" />
                <span v-else class="player-empty"></span>
            </div>
            <div class="player-text">
                <span class="player-title">{{ titleText }}</span>
                <span class="player-artist">{{ artistText }}</span>
            </div>
        </div>
        <!-- The dial sends the position only when it is released -->
        <div class="seek">
            <output>{{ formatDuration(shownPosition) }}</output>
            <input
                class="dial"
                type="range"
                min="0"
                :max="duration"
                step="1"
                :value="shownPosition"
                :disabled="!radio.can_edit || !hasSong"
                :aria-label="t('radios.player.seek')"
                @input="onSeekInput"
                @change="onSeekRelease"
            >
            <output>{{ formatDuration(duration) }}</output>
        </div>
        <div class="transport">
            <button
                type="button"
                class="btn btn-secondary btn-icon"
                :disabled="!radio.can_edit || !hasSong"
                :title="t('radios.player.previous')"
                :aria-label="t('radios.player.previous')"
                @click="player.previous(radio.id)"
            >
                <i class="fa-solid fa-backward-step" aria-hidden="true"></i>
            </button>
            <button
                type="button"
                class="btn btn-primary btn-icon play"
                :class="{ blocked: isBlocked }"
                :disabled="!canPress"
                :title="playTitle"
                :aria-label="playTitle"
                @click="togglePlay"
            >
                <i class="fa-solid" :class="showsPause ? 'fa-pause' : 'fa-play'" aria-hidden="true"></i>
            </button>
            <button
                type="button"
                class="btn btn-secondary btn-icon"
                :disabled="!radio.can_edit || !hasSong"
                :title="t('radios.player.next')"
                :aria-label="t('radios.player.next')"
                @click="player.next(radio.id)"
            >
                <i class="fa-solid fa-forward-step" aria-hidden="true"></i>
            </button>
        </div>
        <!-- The only sound of the app: it goes with this page, and the radio goes on for the others -->
        <audio
            ref="audio"
            preload="auto"
            @playing="onAudioPlaying"
            @pause="onAudioStopped"
            @ended="onAudioStopped"
            @error="reportError"
        ></audio>
    </AppSheet>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from './AppSheet.vue';
import MiniDisc from './MiniDisc.vue';
import { songFileUrl } from '../api/songs.js';
import { formatDuration, getRadioShellClass, joinArtistNames } from '../songDisplay.js';
import { connectSongGain } from '../songGain.js';
import { useArtistsStore, useSongsStore } from '../stores/library.js';
import { usePlayerStore } from '../stores/player.js';
import { useToastStore } from '../stores/toasts.js';

//The time of the file may be this far from the one of the server before it is corrected
const MAX_DRIFT_SECONDS = 1.5;
const MS_IN_SECOND = 1000;
//The dial and the time are moved by a timer, not by the events of the audio
const TICK_MS = 250;
//The browser refused to start the sound by itself
const BLOCKED_ERROR = 'NotAllowedError';

//The player of a radio: the song that is on with its big MiniDisc, the dial and the keys. The one audio element of the app is
//here and goes with the page: this browser hears the radio only while the page is open, and the server goes on. The sound follows
//the state of the server (song, place, paused or not) and never goes on to the next song by itself. The keys are for the editors
//of the radio; the rest only hear it
const props = defineProps({
    //A radio of stores/library.js
    radio: { type: Object, required: true },
    //The listing of its queue, for the place of the song in it
    listing: { type: Object, required: true }
});

const { t } = useI18n();
const player = usePlayerStore();
const songs = useSongsStore();
const artists = useArtistsStore();
const toasts = useToastStore();
const audio = ref(null);
//The second the dial is at while it is being dragged; null the rest of the time
const draggedPosition = ref(null);
//The clock of the timer, and the time of the file while it sounds here
const now = ref(performance.now());
const audioTime = ref(0);
const isAudioPlaying = ref(false);
//The browser refused to play: the server plays but this page is mute until one click
const isBlocked = ref(false);
//The song whose file the audio element has
let loadedSongId = null;
//The sound of the audio element, with the gain of the song
let sound = null;
let timer = null;

const shellClass = computed(function () {
    return getRadioShellClass(props.radio);
});

const state = computed(function () {
    return player.states[props.radio.id];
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

const isPaused = computed(function () {
    return hasSong.value && state.value.is_paused;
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

//While the audio plays here its own time; else the position of the server plus what passed since it was read
const shownPosition = computed(function () {
    if (draggedPosition.value !== null) {
        return draggedPosition.value;
    }
    if (!hasSong.value) {
        return 0;
    }
    if (isAudioPlaying.value) {
        return Math.min(audioTime.value, duration.value);
    }
    return Math.min(getServerPosition(now.value), duration.value);
});

//The play key is for the editors; a blocked sound is unlocked by anyone, as it asks the server nothing
const canPress = computed(function () {
    return isBlocked.value || (props.radio.can_edit && props.listing.total !== 0);
});

const showsPause = computed(function () {
    return isSounding.value && !isBlocked.value;
});

const playTitle = computed(function () {
    if (isBlocked.value) {
        return t('radios.player.blocked');
    }
    return showsPause.value ? t('radios.player.pause') : t('radios.player.play');
});

const titleText = computed(function () {
    if (!hasSong.value) {
        return t('radios.player.nothing');
    }
    return song.value === undefined ? '' : song.value.title;
});

const artistText = computed(function () {
    if (song.value === undefined) {
        return '';
    }
    return joinArtistNames(song.value, artists, t('app.library.unknownArtist'));
});

//N of M while the song is in the part of the queue that is loaded, else only how many there are
const countText = computed(function () {
    const total = props.listing.total ?? 0;
    if (!hasSong.value) {
        return t('app.library.total', { total: total }, total);
    }
    const index = props.listing.ids.indexOf(state.value.song_id);
    if (index === -1) {
        return t('app.library.total', { total: total }, total);
    }
    return t('radios.player.count', { position: index + 1, total: total });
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

watch(songGain, function (gain) {
    sound.setSongGain(gain);
});

onMounted(function () {
    sound = connectSongGain(audio.value);
    sound.addStateListener(checkSoundBlocked);
    sound.setSongGain(songGain.value);
    syncAudio();
    timer = setInterval(tick, TICK_MS);
});

//Leaving the page stops the sound here; a removed audio element would go on sounding
onBeforeUnmount(function () {
    clearInterval(timer);
    silence();
    sound.removeStateListener(checkSoundBlocked);
    sound.disconnectSound();
});

//Where the song is for the server now: its position, plus what passed since it was read while it plays
function getServerPosition(at) {
    let position = state.value.position;
    if (!state.value.is_paused) {
        position += (at - state.value.receivedAt) / MS_IN_SECOND;
    }
    return position;
}

function tick() {
    now.value = performance.now();
    if (isAudioPlaying.value) {
        audioTime.value = audio.value.currentTime;
    }
}

//The audio takes the song and the place of the state, and plays or pauses as it says
function syncAudio() {
    if (!hasSong.value) {
        silence();
        return;
    }
    const target = getServerPosition(performance.now());
    if (loadedSongId !== state.value.song_id) {
        loadedSongId = state.value.song_id;
        audio.value.src = songFileUrl(state.value.song_id);
        audio.value.currentTime = target;
    } else if (Math.abs(audio.value.currentTime - target) > MAX_DRIFT_SECONDS) {
        audio.value.currentTime = target;
    }
    if (state.value.is_paused) {
        isBlocked.value = false;
        audio.value.pause();
        return;
    }
    sound.resumeSound();
    audio.value.play().then(checkSoundBlocked).catch(onPlayRefused);
}

//The file plays, but it is mute until the browser lets the sound start
function checkSoundBlocked() {
    if (audio.value.paused) {
        return;
    }
    isBlocked.value = !sound.isSoundRunning();
}

//A play blocked by the browser is shown on the play key; any other failure is the one of the file, which has its event
function onPlayRefused(error) {
    if (error.name === BLOCKED_ERROR) {
        isBlocked.value = true;
    }
}

//Nothing sounds: the file goes away
function silence() {
    isBlocked.value = false;
    if (loadedSongId === null) {
        return;
    }
    audio.value.pause();
    audio.value.removeAttribute('src');
    audio.value.load();
    loadedSongId = null;
    isAudioPlaying.value = false;
    audioTime.value = 0;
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

//A blocked sound is unlocked by this click, without asking the server; otherwise it pauses what sounds, or plays
function togglePlay() {
    sound.resumeSound();
    if (isBlocked.value) {
        syncAudio();
        return;
    }
    if (isSounding.value) {
        player.pause(props.radio.id);
        return;
    }
    player.play(props.radio.id);
}

function onSeekInput(event) {
    draggedPosition.value = Number(event.target.value);
}

//Released: the position goes to the server, and the dial follows the answer
async function onSeekRelease(event) {
    const position = Number(event.target.value);
    draggedPosition.value = position;
    await player.seek(props.radio.id, position);
    draggedPosition.value = null;
}
</script>
