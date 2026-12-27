<template>
    <section class="page party-view">
        <AppLoading v-if="state === STATE.LOADING" />
        <div v-else-if="state === STATE.DEAD" class="notice-block">
            <i class="fa-solid fa-link-slash" aria-hidden="true"></i>
            <p class="message">{{ t('party.dead') }}</p>
        </div>
        <div v-else-if="state === STATE.FAILED" class="notice-block">
            <p class="message">{{ t('party.loadFailed') }}</p>
            <button type="button" class="btn btn-secondary" @click="load">{{ t('party.retry') }}</button>
        </div>
        <template v-else>
            <header class="party-head">
                <h1 class="party-name">{{ name }}</h1>
                <span class="party-count">{{ t('party.songCount', { count: total }, total) }}</span>
            </header>

            <div class="player">
                <div class="cover">
                    <img
                        v-if="current !== null && current.has_cover"
                        :key="current.id"
                        :src="buildPartyCoverUrl(token, current.id)"
                        alt=""
                    >
                    <i v-else class="fa-solid fa-tower-broadcast" aria-hidden="true"></i>
                </div>
                <div class="now">
                    <p class="now-title">{{ current === null ? t('party.nothingPlaying') : current.title }}</p>
                    <p v-if="current !== null" class="now-artists">{{ getArtistsText(current) }}</p>
                </div>

                <div class="progress">
                    <span class="time">{{ formatTime(position) }}</span>
                    <input
                        type="range"
                        class="seek"
                        min="0"
                        :max="duration"
                        step="1"
                        :value="position"
                        :disabled="current === null"
                        :aria-label="t('party.progress')"
                        @input="seek"
                    >
                    <span class="time">{{ formatTime(duration) }}</span>
                </div>

                <div class="controls">
                    <button
                        type="button"
                        class="btn btn-secondary btn-icon"
                        :title="t('party.previous')"
                        :aria-label="t('party.previous')"
                        @click="playPrevious"
                    >
                        <i class="fa-solid fa-backward-step" aria-hidden="true"></i>
                    </button>
                    <button
                        type="button"
                        class="btn btn-primary btn-icon play"
                        :title="isPlaying ? t('party.pause') : t('party.play')"
                        :aria-label="isPlaying ? t('party.pause') : t('party.play')"
                        @click="togglePlay"
                    >
                        <i class="fa-solid" :class="isPlaying ? 'fa-pause' : 'fa-play'" aria-hidden="true"></i>
                    </button>
                    <button
                        type="button"
                        class="btn btn-secondary btn-icon"
                        :title="t('party.next')"
                        :aria-label="t('party.next')"
                        @click="playNext"
                    >
                        <i class="fa-solid fa-forward-step" aria-hidden="true"></i>
                    </button>
                </div>

                <div class="volume">
                    <i class="fa-solid fa-volume-high" aria-hidden="true"></i>
                    <input
                        v-model.number="volume"
                        type="range"
                        min="0"
                        max="1"
                        step="0.01"
                        :aria-label="t('party.volume')"
                    >
                </div>
                <p v-if="isStopped" class="stopped">{{ t('party.stopped') }}</p>
            </div>

            <div class="queue">
                <h2 class="queue-title">{{ t('party.queue') }}</h2>
                <p v-if="songs.length === 0" class="message">{{ t('party.empty') }}</p>
                <ol v-else class="queue-list">
                    <li v-for="(song, index) in songs" :key="song.id">
                        <button
                            type="button"
                            class="queue-song"
                            :class="{ 'is-current': index === currentIndex, 'is-dim': !song.is_playable }"
                            :disabled="!song.is_playable"
                            @click="playIndex(index)"
                        >
                            <span class="queue-cover">
                                <img
                                    v-if="song.has_cover"
                                    :src="buildPartyCoverUrl(token, song.id)"
                                    loading="lazy"
                                    alt=""
                                >
                                <i v-else class="fa-solid fa-music" aria-hidden="true"></i>
                            </span>
                            <span class="queue-text">
                                <span class="queue-song-title">{{ song.title }}</span>
                                <span class="queue-song-artists">
                                    {{ song.is_playable ? getArtistsText(song) : t('party.unplayable') }}
                                </span>
                            </span>
                            <span class="queue-time">{{ formatTime(song.duration ?? 0) }}</span>
                        </button>
                    </li>
                </ol>
            </div>
        </template>

        <!-- The only audio element: the page plays whatever song it is on, the controls above drive it -->
        <audio
            ref="audio"
            preload="auto"
            @ended="playNext"
            @error="skipFailedSong"
            @timeupdate="readPosition"
            @loadedmetadata="readDuration"
            @durationchange="readDuration"
            @play="markPlaying(true)"
            @pause="markPlaying(false)"
            @playing="forgetFailures"
        ></audio>
    </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { buildPartyCoverUrl, buildPartyFileUrl, getParty, PARTY_PAGE_SIZE, scrollPartySongs } from '../api/party.js';
import { connectSongGain } from '../songGain.js';
import AppLoading from '../components/AppLoading.vue';

const props = defineProps({
    token: { type: String, required: true }
});

//The page of the party: no session, no header, no WS. Everybody listens at their own pace, nothing is synchronised
const STATE = {
    LOADING: 'loading',
    READY: 'ready',
    DEAD: 'dead',
    FAILED: 'failed'
};
const NOT_FOUND_STATUS = 404;
//Songs in a row that fail to load before it stops and says so
const FAILURES_TO_STOP = 3;
//The queue is read again when this many playable songs or fewer are left, and at most once in a while
const SONGS_LEFT_TO_READ = 3;
const READ_GAP_MS = 15000;
//Before this many seconds into a song, previous goes to the song before; after, it starts this one again
const RESTART_SECONDS = 3;
const SECONDS_IN_MINUTE = 60;

const { t } = useI18n();
const audio = ref(null);
const state = ref(STATE.LOADING);
const name = ref('');
const songs = ref([]);
const total = ref(0);
const currentIndex = ref(-1);
const isPlaying = ref(false);
const position = ref(0);
const duration = ref(0);
const volume = ref(1);
const isStopped = ref(false);
//The sound of the audio element, with the gain of the song
let sound = null;
let failuresInRow = 0;
let lastReadAt = 0;
let isReading = false;

const current = computed(function () {
    if (currentIndex.value === -1) {
        return null;
    }
    return songs.value[currentIndex.value];
});

watch(function () {
    return props.token;
}, load, { immediate: true });

watch(volume, function (value) {
    audio.value.volume = value;
});

onMounted(function () {
    sound = connectSongGain(audio.value);
    setUpMediaSession();
});

onBeforeUnmount(function () {
    audio.value.pause();
    audio.value.removeAttribute('src');
    sound.disconnectSound();
    tearDownMediaSession();
});

//The name and the queue; a dead link is a 404 and says so
async function load() {
    state.value = STATE.LOADING;
    currentIndex.value = -1;
    isStopped.value = false;
    failuresInRow = 0;
    try {
        const party = await getParty(props.token);
        name.value = party.name;
        await readQueue();
        state.value = STATE.READY;
    } catch (error) {
        state.value = error.statusCode === NOT_FOUND_STATUS ? STATE.DEAD : STATE.FAILED;
    }
}

//The whole queue in order; the song that plays keeps its place when the queue has grown or lost songs
async function readQueue() {
    isReading = true;
    const read = [];
    let cursor = null;
    let readTotal = 0;
    try {
        do {
            const page = await scrollPartySongs(props.token, { cursor: cursor, limit: PARTY_PAGE_SIZE });
            read.push(...page.items);
            cursor = page.next_cursor;
            readTotal = page.total;
        } while (cursor !== null);
    } finally {
        isReading = false;
    }
    const playingId = current.value === null ? null : current.value.id;
    songs.value = read;
    total.value = readTotal;
    currentIndex.value = findIndexOfSong(playingId);
    lastReadAt = Date.now();
}

//A radio grows: the queue is read again without a word, and a link that died meanwhile stops the music
async function readQueueAgain() {
    try {
        await readQueue();
    } catch (error) {
        if (error.statusCode === NOT_FOUND_STATUS) {
            audio.value.pause();
            state.value = STATE.DEAD;
        }
    }
}

function findIndexOfSong(songId) {
    for (let index = 0; index < songs.value.length; index++) {
        if (songs.value[index].id === songId) {
            return index;
        }
    }
    return -1;
}

//The first song that has a file from the index on, going forward; -1 when there is none
function findPlayableForward(from) {
    for (let index = from; index < songs.value.length; index++) {
        if (songs.value[index].is_playable) {
            return index;
        }
    }
    return -1;
}

function findPlayableBackward(from) {
    for (let index = from; index >= 0; index--) {
        if (songs.value[index].is_playable) {
            return index;
        }
    }
    return -1;
}

function countPlayableLeft() {
    let left = 0;
    for (let index = currentIndex.value + 1; index < songs.value.length; index++) {
        if (songs.value[index].is_playable) {
            left += 1;
        }
    }
    return left;
}

function playIndex(index) {
    const song = songs.value[index];
    currentIndex.value = index;
    isStopped.value = false;
    position.value = 0;
    duration.value = song.duration ?? 0;
    audio.value.src = buildPartyFileUrl(props.token, song.id);
    sound.setSongGain(song.replaygain_track_gain);
    sound.resumeSound();
    audio.value.play().catch(ignoreRejectedPlay);
    updateMediaSession(song);
    if (countPlayableLeft() <= SONGS_LEFT_TO_READ && !isReading && Date.now() - lastReadAt > READ_GAP_MS) {
        readQueueAgain();
    }
}

//The browser may refuse to start by itself: the play button does it. A song that cannot be loaded says so on its own event
function ignoreRejectedPlay() {
    isPlaying.value = !audio.value.paused;
}

//The next song with a file; at the end the queue is read again first, because it may have grown, and when it really ends it
//starts over. Nothing playable at all stops it
async function playNext() {
    let index = findPlayableForward(currentIndex.value + 1);
    if (index === -1 && !isReading) {
        await readQueueAgain();
        if (state.value === STATE.DEAD) {
            return;
        }
        index = findPlayableForward(currentIndex.value + 1);
    }
    if (index === -1) {
        index = findPlayableForward(0);
    }
    if (index === -1) {
        audio.value.pause();
        return;
    }
    playIndex(index);
}

function playPrevious() {
    if (current.value === null) {
        return;
    }
    if (audio.value.currentTime > RESTART_SECONDS) {
        audio.value.currentTime = 0;
        return;
    }
    const index = findPlayableBackward(currentIndex.value - 1);
    if (index === -1) {
        audio.value.currentTime = 0;
        return;
    }
    playIndex(index);
}

function togglePlay() {
    if (current.value === null) {
        const first = findPlayableForward(0);
        if (first !== -1) {
            playIndex(first);
        }
        return;
    }
    if (isStopped.value) {
        failuresInRow = 0;
        playIndex(currentIndex.value);
        return;
    }
    if (audio.value.paused) {
        sound.resumeSound();
        audio.value.play().catch(ignoreRejectedPlay);
    } else {
        audio.value.pause();
    }
}

//A song that fails to load is skipped; the third in a row stops it and says so
function skipFailedSong() {
    failuresInRow += 1;
    if (failuresInRow >= FAILURES_TO_STOP) {
        audio.value.pause();
        isStopped.value = true;
        return;
    }
    playNext();
}

function forgetFailures() {
    failuresInRow = 0;
}

function markPlaying(value) {
    isPlaying.value = value;
    if ('mediaSession' in navigator) {
        navigator.mediaSession.playbackState = value ? 'playing' : 'paused';
    }
}

function seek(event) {
    audio.value.currentTime = Number(event.target.value);
}

function readPosition() {
    position.value = audio.value.currentTime;
}

//The length the file says, else the one the queue gave
function readDuration() {
    if (Number.isFinite(audio.value.duration)) {
        duration.value = audio.value.duration;
    }
}

function getArtistsText(song) {
    if (song.artists.length === 0) {
        return t('party.unknownArtist');
    }
    return song.artists.join(', ');
}

function formatTime(seconds) {
    const whole = Math.floor(seconds);
    const rest = String(whole % SECONDS_IN_MINUTE).padStart(2, '0');
    return Math.floor(whole / SECONDS_IN_MINUTE) + ':' + rest;
}

//The lock screen and the headphones: the song that plays, and the keys that drive it
function setUpMediaSession() {
    if (!('mediaSession' in navigator)) {
        return;
    }
    navigator.mediaSession.setActionHandler('play', togglePlay);
    navigator.mediaSession.setActionHandler('pause', togglePlay);
    navigator.mediaSession.setActionHandler('previoustrack', playPrevious);
    navigator.mediaSession.setActionHandler('nexttrack', playNext);
    navigator.mediaSession.setActionHandler('seekto', function (details) {
        audio.value.currentTime = details.seekTime;
    });
}

function tearDownMediaSession() {
    if (!('mediaSession' in navigator)) {
        return;
    }
    for (const action of ['play', 'pause', 'previoustrack', 'nexttrack', 'seekto']) {
        navigator.mediaSession.setActionHandler(action, null);
    }
    navigator.mediaSession.metadata = null;
}

function updateMediaSession(song) {
    if (!('mediaSession' in navigator)) {
        return;
    }
    const artwork = [];
    if (song.has_cover) {
        const coverUrl = new URL(buildPartyCoverUrl(props.token, song.id), location.href).href;
        artwork.push({ src: coverUrl, sizes: '512x512', type: 'image/webp' });
    }
    navigator.mediaSession.metadata = new MediaMetadata({
        title: song.title,
        artist: song.artists.join(', '),
        album: song.album ?? '',
        artwork: artwork
    });
}
</script>
