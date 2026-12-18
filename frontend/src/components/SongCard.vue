<template>
    <article
        class="song-card"
        :class="cardClasses"
        tabindex="0"
        :aria-label="song.title"
        :title="failureMessage"
        @click="onCardClick"
        @keydown.enter="onCardClick"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="endPress"
        @pointercancel="endPress"
        @contextmenu="onContextMenu"
    >
        <button
            v-if="isSelectable"
            type="button"
            class="select"
            :class="{ checked: isSelected }"
            role="checkbox"
            :aria-checked="isSelected ? 'true' : 'false'"
            :aria-label="t('app.selection.pick')"
            :title="t('app.selection.pick')"
            @click.stop="toggleSelect"
            @keydown.enter.stop.prevent="toggleSelect"
        >
            <span class="tick" aria-hidden="true"></span>
        </button>
        <div class="flip">
            <div class="inner">
                <div class="face front">
                    <div class="disc">
                        <span class="ov-record"></span>
                    </div>
                    <div v-if="image !== null && !hasFailed" class="cover">
                        <img
                            class="backdrop"
                            :class="{ loaded: isLoaded }"
                            :src="image"
                            alt=""
                            aria-hidden="true"
                            loading="lazy"
                            decoding="async"
                        >
                        <img
                            class="image"
                            :class="{ loaded: isLoaded }"
                            :src="image"
                            alt=""
                            loading="lazy"
                            decoding="async"
                            @load="isLoaded = true"
                            @error="hasFailed = true"
                        >
                    </div>
                    <span class="shutter"></span>
                    <span v-if="tag !== null" class="tag" :class="tag.tone">
                        <span :class="{ blink: tag.blink }">{{ t(tag.text) }}</span>
                    </span>
                    <div class="label">
                        <span class="title">{{ song.title }}</span>
                        <span class="subtitle" :class="subtitleClass">{{ subtitle }}</span>
                    </div>
                    <span class="gloss" aria-hidden="true"></span>
                </div>

                <div class="face back">
                    <div class="platter">
                        <span class="ov-record"></span>
                    </div>
                    <span class="gate-slot">
                        <span class="gate"></span>
                    </span>
                    <div class="info">
                        <span class="info-title">{{ song.title }}</span>
                        <span v-for="(line, index) in backLines" :key="index" class="line">{{ line }}</span>
                        <span v-if="failureText !== null" class="reason">{{ failureText }}</span>
                        <span v-if="failureMessage" class="message">{{ failureMessage }}</span>
                    </div>
                </div>
            </div>
        </div>
    </article>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { SONG_STATUS } from '../songStatus.js';
import { useAlbumsStore, useArtistsStore, useGenresStore } from '../stores/library.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useSongSelectionStore } from '../stores/songSelection.js';

//Statuses whose file has its cover inside
const SAVED_STATUSES = [SONG_STATUS.READY, SONG_STATUS.ALTERED, SONG_STATUS.PLACE_PENDING, SONG_STATUS.TAG_UNSURE];
//What the LCD tag on the cover window says while the song is not ready; the tone sets its colour and the card's motion
const TAGS = {
    [SONG_STATUS.DOWNLOADING]: { text: 'app.songCard.tags.downloading', tone: 'busy', blink: true },
    [SONG_STATUS.TAG_PENDING]: { text: 'app.songCard.tags.tagging', tone: 'tagging', blink: true },
    [SONG_STATUS.FAILED]: { text: 'app.songCard.tags.failed', tone: 'failed', blink: false },
    [SONG_STATUS.TAG_FAILED]: {
        text: 'app.songCard.tags.tagFailed',
        tone: 'failed',
        blink: false
    },
    [SONG_STATUS.MISSING]: { text: 'crud.songCard.missing', tone: 'failed', blink: false },
    [SONG_STATUS.TAG_UNSURE]: { text: 'app.songCard.tags.unsure', tone: 'unsure', blink: false }
};
//What the label says instead of the artists while the song is not ready
const STATUS_TEXTS = {
    [SONG_STATUS.DOWNLOADING]: 'app.songStatus.downloading',
    [SONG_STATUS.TAG_PENDING]: 'app.songStatus.tagPending',
    [SONG_STATUS.FAILED]: 'app.songStatus.failed',
    [SONG_STATUS.MISSING]: 'crud.songStatus.missing'
};

//A touch held this long without moving this much starts the selection
const LONG_PRESS_MS = 500;
const MOVE_LIMIT = 10;

const props = defineProps({
    //A SongResource of the API
    song: { type: Object, required: true },
    //The listing of stores/listings.js this card is in; null when the card is not part of a selectable list
    listing: { type: Object, default: null }
});

const { t, te } = useI18n();
const albums = useAlbumsStore();
const artists = useArtistsStore();
const genres = useGenresStore();
const songWindow = useSongWindowStore();
const selection = useSongSelectionStore();
const isLoaded = ref(false);
const hasFailed = ref(false);

const tag = computed(function () {
    return TAGS[props.song.status] ?? null;
});

//Only a card with its list can be picked; a card without one opens its window as before
const isSelectable = computed(function () {
    return props.listing !== null;
});

const isSelected = computed(function () {
    return isSelectable.value && selection.has(props.song.id);
});

//The shell of the card: a song takes the one of its id, a failed one (download or tagging) the grey
const cardClasses = computed(function () {
    const classes = [];
    if (
        props.song.status === SONG_STATUS.FAILED ||
        props.song.status === SONG_STATUS.TAG_FAILED ||
        props.song.status === SONG_STATUS.MISSING
    ) {
        classes.push('ov-shell-failed');
    } else {
        classes.push('ov-shell-' + (props.song.id % 8));
    }
    if (tag.value !== null) {
        classes.push(tag.value.tone);
    }
    //A card of a list can be picked; while any song is picked, every such card shows its checkbox
    if (isSelectable.value) {
        classes.push('selectable');
    }
    if (isSelectable.value && selection.isActive) {
        classes.push('picking');
    }
    if (isSelected.value) {
        classes.push('selected');
    }
    return classes;
});

//Its album, once the store has it; null for a single
const album = computed(function () {
    if (props.song.album_id === null) {
        return null;
    }
    return albums.byId[props.song.album_id] ?? null;
});

//Its own picture, else its album's; without either the disc shows plain
const image = computed(function () {
    if (!SAVED_STATUSES.includes(props.song.status)) {
        return null;
    }
    return props.song.cover ?? album.value?.image ?? null;
});

//What the service said when it failed, or why it waits to be identified, on the tooltip of the card
const failureMessage = computed(function () {
    if (props.song.status === SONG_STATUS.TAG_PENDING && props.song.tag_hint) {
        return props.song.tag_hint;
    }
    if (props.song.failure === null || props.song.failure === undefined) {
        return null;
    }
    return props.song.failure.message;
});

//Only for a failed song: the reason in words, the generic text when there is none
const failureText = computed(function () {
    if (props.song.status !== SONG_STATUS.FAILED && props.song.status !== SONG_STATUS.TAG_FAILED) {
        return null;
    }
    const prefix = props.song.status === SONG_STATUS.TAG_FAILED ? 'app.tagFailures.' : 'app.downloadFailures.';
    const fallback = props.song.status === SONG_STATUS.TAG_FAILED ? 'app.songStatus.tagFailed' : 'app.songStatus.failed';
    const failure = props.song.failure;
    if (!failure) {
        return t(fallback);
    }
    const key = prefix + failure.reason;
    return te(key) ? t(key) : t(fallback);
});

const artistNames = computed(function () {
    const names = [];
    for (const artistId of props.song.artist_ids) {
        if (artists.byId[artistId] !== undefined) {
            names.push(artists.byId[artistId].name);
        }
    }
    if (names.length === 0) {
        return t('app.library.unknownArtist');
    }
    return names.join(', ');
});

//While it is not ready, what is going on with it instead of the artists
const subtitle = computed(function () {
    if (failureText.value !== null) {
        return failureText.value;
    }
    if (STATUS_TEXTS[props.song.status] !== undefined) {
        return t(STATUS_TEXTS[props.song.status]);
    }
    return artistNames.value;
});

const subtitleClass = computed(function () {
    if (tag.value === null) {
        return '';
    }
    return tag.value.tone;
});

//The info on the back: artists, album, year and length, genres, bitrate; a failed song has only its reason
const backLines = computed(function () {
    const song = props.song;
    if (failureText.value !== null) {
        return [];
    }
    if (STATUS_TEXTS[song.status] !== undefined) {
        return [artistNames.value, t(STATUS_TEXTS[song.status])];
    }
    const lines = [artistNames.value];
    if (album.value !== null) {
        lines.push(album.value.name);
    }
    const timing = [];
    const year = album.value?.year ?? null;
    if (year !== null) {
        timing.push(String(year));
    }
    if (song.duration !== null && song.duration !== undefined) {
        timing.push(formatDuration(song.duration));
    }
    if (timing.length > 0) {
        lines.push(timing.join('  /  '));
    }
    const genreNames = [];
    for (const genreId of song.genre_ids) {
        if (genres.byId[genreId] !== undefined) {
            genreNames.push(genres.byId[genreId].name);
        }
    }
    if (genreNames.length > 0) {
        lines.push(genreNames.join(', '));
    }
    if (song.bit_rate !== null && song.bit_rate !== undefined) {
        lines.push(t('app.songCard.bitrate', { rate: song.bit_rate }));
    }
    return lines;
});

//A new picture, a new cover after the tagger: tried again from scratch
watch(image, function () {
    isLoaded.value = false;
    hasFailed.value = false;
});

//The long press of a touch: its timer, where the finger went down, and whether it already picked the song
let pressTimer = null;
let pressStart = null;
let pressFired = false;

onBeforeUnmount(endPress);

//A plain click opens the window, picked songs or not; with Ctrl or Cmd it picks the song; Alt or Shift picks
//every song from the last one picked one by one up to this one. A card without a list always opens its window
function onCardClick(event) {
    //The click that follows a long press is the press's: it neither opens the window nor toggles again
    if (pressFired) {
        pressFired = false;
        return;
    }
    if (!isSelectable.value) {
        openWindow(event);
        return;
    }
    if (event.altKey || event.shiftKey) {
        selection.selectRange(props.song.id, props.listing);
        return;
    }
    if (event.ctrlKey || event.metaKey) {
        selection.toggle(props.song.id, props.listing);
        return;
    }
    openWindow(event);
}

//The checkbox picks its song; with Alt or Shift, every song from the last one picked one by one up to this one
function toggleSelect(event) {
    if (event.altKey || event.shiftKey) {
        selection.selectRange(props.song.id, props.listing);
        return;
    }
    selection.toggle(props.song.id, props.listing);
}

//A touch held still starts the selection with its song; the browser keeps scrolling when the finger moves
function onPointerDown(event) {
    pressFired = false;
    endPress();
    if (!isSelectable.value || event.pointerType !== 'touch') {
        return;
    }
    pressStart = {
        x: event.clientX,
        y: event.clientY
    };
    pressTimer = setTimeout(function () {
        pressTimer = null;
        pressFired = true;
        selection.toggle(props.song.id, props.listing);
    }, LONG_PRESS_MS);
}

//Moved too far: it is a scroll, not a long press
function onPointerMove(event) {
    if (pressStart === null) {
        return;
    }
    const distance = Math.hypot(event.clientX - pressStart.x, event.clientY - pressStart.y);
    if (distance >= MOVE_LIMIT) {
        endPress();
    }
}

//The finger is up, cancelled by the browser, or the card goes away
function endPress() {
    clearTimeout(pressTimer);
    pressTimer = null;
    pressStart = null;
}

//The menu of the phone does not open for the long press that picked the song
function onContextMenu(event) {
    if (pressFired) {
        event.preventDefault();
    }
}

//Its window opens beside the card
function openWindow(event) {
    songWindow.open(props.song.id, event.currentTarget.getBoundingClientRect(), props.listing);
}

//Seconds into m:ss
function formatDuration(seconds) {
    const minutes = Math.floor(seconds / 60);
    return minutes + ':' + String(seconds % 60).padStart(2, '0');
}
</script>
