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
                <MiniDisc :song="song" :expiry-text="expiryText" />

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
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import MiniDisc from './MiniDisc.vue';
import { formatDuration, getSongShellClass, STATUS_TEXTS, useSongDisplay } from '../songDisplay.js';
import { useSongPick } from '../songPick.js';
import { SONG_STATUS } from '../songStatus.js';
import { useAlbumsStore, useGenresStore } from '../stores/library.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useSongSelectionStore } from '../stores/songSelection.js';

const props = defineProps({
    //A SongResource of the API
    song: { type: Object, required: true },
    //The listing of stores/listings.js this card is in; null when the card is not part of a selectable list
    listing: { type: Object, default: null },
    //What the page that draws the card says of it, already translated: lines under the ones of the back, and when it
    //expires, under the hourglass on the cover
    notes: {
        type: Array,
        default: function () {
            return [];
        }
    },
    expiryText: { type: String, default: '' }
});

const { t } = useI18n();
const albums = useAlbumsStore();
const genres = useGenresStore();
const songWindow = useSongWindowStore();
const selection = useSongSelectionStore();
const { failureText, artistNames } = useSongDisplay(function () {
    return props.song;
});
const {
    isSelectable,
    isSelected,
    onClick,
    toggleSelect,
    onPointerDown,
    onPointerMove,
    endPress,
    onContextMenu
} = useSongPick(
    function () {
        return props.song;
    },
    function () {
        return props.listing;
    }
);

//The shell of the card, and the state of the selection: a card of a list can be picked; while any song is picked, every
//such card shows its checkbox
const cardClasses = computed(function () {
    const classes = [getSongShellClass(props.song)];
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

//The info on the back, then the notes of the page
const backLines = computed(function () {
    return [...songLines.value, ...props.notes];
});

//Artists, album, year and length, genres, bitrate; a failed song has only its reason
const songLines = computed(function () {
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

//A plain click opens the window, picked songs or not; the keys that pick are in useSongPick
function onCardClick(event) {
    onClick(event, openWindow);
}

//Its panel opens at the side of the screen
function openWindow() {
    songWindow.open(props.song.id, props.listing);
}
</script>
