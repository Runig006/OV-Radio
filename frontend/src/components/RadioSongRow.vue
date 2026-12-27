<template>
    <li
        class="queue-row"
        :class="rowClasses"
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
            :aria-label="t('radios.row.pick', { title: song.title })"
            :title="t('app.selection.pick')"
            @click.stop="toggleSelect"
        >
            <span class="tick" aria-hidden="true"></span>
        </button>
        <!-- A click on the row plays it: only for who edits the radio, and once the file of the song is there -->
        <div
            class="pick"
            :role="canPlay ? 'button' : null"
            :tabindex="canPlay ? 0 : null"
            :aria-current="isCurrent ? 'true' : null"
            :aria-label="canPlay ? t('radios.row.play', { title: song.title }) : null"
            :title="isPlayable ? null : t('radios.row.waiting')"
            @click="onPickClick"
            @keydown.enter="onPickClick"
        >
            <span class="place">{{ place }}</span>
            <span class="row-disc" aria-hidden="true">
                <MiniDisc :song="song" :expiry-text="expiryText" :spinning="isCurrent && isSounding" compact />
            </span>
            <span class="row-label">
                <span class="row-name">{{ song.title }}</span>
                <span class="row-sub" :class="subtitleClass">{{ subtitle }}</span>
            </span>
            <span class="facts">
                <span>{{ durationText }}</span>
                <span class="origin">{{ originText }}</span>
            </span>
        </div>
        <button
            type="button"
            class="btn btn-secondary btn-icon"
            :title="t('radios.row.details', { title: song.title })"
            :aria-label="t('radios.row.details', { title: song.title })"
            @click="openWindow"
        >
            <i class="fa-solid fa-magnifying-glass" aria-hidden="true"></i>
        </button>
        <button
            v-if="radio.can_edit"
            type="button"
            class="btn btn-secondary btn-icon drop"
            :disabled="isRemoving"
            :title="t('radios.row.remove', { title: song.title })"
            :aria-label="t('radios.row.remove', { title: song.title })"
            @click="removeSong"
        >
            <i class="fa-solid fa-xmark" aria-hidden="true"></i>
        </button>
    </li>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import MiniDisc from './MiniDisc.vue';
import { removeRadioSongs } from '../api/radios.js';
import { CATALOG_FILE_STATUSES } from '../fileStatus.js';
import { formatDuration, useSongDisplay } from '../songDisplay.js';
import { useSongPick } from '../songPick.js';
import { usePlayerStore } from '../stores/player.js';
import { useSongSelectionStore } from '../stores/songSelection.js';
import { useSongWindowStore } from '../stores/songWindow.js';
import { useToastStore } from '../stores/toasts.js';

//One song of the queue of a radio: its place, its MiniDisc, its label with the title and the artists, the time and how
//it came in, then the keys that open its window and take it out. The current one is outlined and the ones already
//played are dimmed
const props = defineProps({
    //A SongResource of the API
    song: { type: Object, required: true },
    //The radio of the page, as stores/library.js has it
    radio: { type: Object, required: true },
    //The listing of the queue, for the selection and the window of the song
    listing: { type: Object, required: true },
    //The place in the queue, from 1
    place: { type: Number, required: true },
    //How the song came into the queue (RADIO_ORIGIN); the entry of the queue has it, not the song
    origin: { type: Number, default: null },
    //When a temporary song goes, already translated; empty for one that stays
    expiryText: { type: String, default: '' },
    isCurrent: { type: Boolean, default: false },
    isPast: { type: Boolean, default: false },
    //The radio sounds now
    isSounding: { type: Boolean, default: false }
});

const { t } = useI18n();
const player = usePlayerStore();
const selection = useSongSelectionStore();
const songWindow = useSongWindowStore();
const toasts = useToastStore();
const isRemoving = ref(false);
const { subtitle, subtitleClass } = useSongDisplay(function () {
    return props.song;
});
const {
    isSelectable,
    isSelected,
    isPicking,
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

//Its file is in the catalog: before that, or after it failed, there is nothing to play
const isPlayable = computed(function () {
    return CATALOG_FILE_STATUSES.includes(props.song.file_status);
});

const canPlay = computed(function () {
    return props.radio.can_edit && isPlayable.value;
});

const rowClasses = computed(function () {
    return {
        current: props.isCurrent,
        past: props.isPast,
        playable: canPlay.value,
        waiting: !isPlayable.value,
        selectable: isSelectable.value,
        picking: isPicking.value,
        selected: isSelected.value
    };
});

const durationText = computed(function () {
    if (props.song.duration === null || props.song.duration === undefined) {
        return '';
    }
    return formatDuration(props.song.duration);
});

const originText = computed(function () {
    if (props.origin === null) {
        return '';
    }
    return t('radios.origin.' + props.origin);
});

//A plain click plays the row; while songs are picked it picks this one instead
function onPickClick(event) {
    onClick(event, playOrPick);
}

function playOrPick() {
    if (selection.isActive) {
        selection.toggle(props.song.id, props.listing);
        return;
    }
    if (canPlay.value) {
        player.play(props.radio.id, props.song.id);
    }
}

//The same panel the cards open
function openWindow() {
    songWindow.open(props.song.id, props.listing);
}

//The song leaves the queue and stays in the library; the queue is read again when the WS says so
async function removeSong() {
    isRemoving.value = true;
    try {
        await removeRadioSongs(props.radio.id, [props.song.id]);
        selection.remove([props.song.id]);
    } catch (error) {
        toasts.showError(error);
    } finally {
        isRemoving.value = false;
    }
}
</script>
