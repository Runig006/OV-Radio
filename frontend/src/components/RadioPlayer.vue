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
        <RadioControls
            :radio="radio"
            :is-queue-empty="listing.total === 0"
        />
    </AppSheet>
</template>

<script setup>
import { computed, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from './AppSheet.vue';
import MiniDisc from './MiniDisc.vue';
import RadioControls from './RadioControls.vue';
import { getRadioShellClass, joinArtistNames } from '../songDisplay.js';
import { useArtistsStore, useSongsStore } from '../stores/library.js';
import { usePlayerStore } from '../stores/player.js';
import { useToastStore } from '../stores/toasts.js';

//The player of a radio: the song that is on with its big MiniDisc, the dial and the keys. It has no sound: the radio
//is heard where the listen key says (components/RadioListener.vue). The keys of the song are for the editors of the
//radio; the rest only see it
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

</script>
