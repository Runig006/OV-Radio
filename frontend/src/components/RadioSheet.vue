<template>
    <AppSheet
        class="radio-sheet"
        :title="radio.name"
        icon="radio"
        :shell-class="shellClass"
        :note="note ?? t('radios.modes.' + radio.mode + '.name')"
    >
        <!-- The song that is on, and the whole radio behind the row -->
        <RouterLink
            class="now"
            :to="{ name: 'radio', params: { id: radio.id } }"
            :aria-label="t('radios.queueOpen', { name: radio.name })"
        >
            <span class="now-disc" aria-hidden="true">
                <MiniDisc v-if="song !== undefined" :song="song" :spinning="isSounding" compact />
            </span>
            <span class="now-text">
                <span class="now-title">{{ title }}</span>
                <span class="now-sub">{{ subtitle }}</span>
            </span>
            <span class="queue-key">{{ t('radios.queueKey', { count: radio.song_count }) }}</span>
        </RouterLink>
        <RadioControls :radio="radio" :is-queue-empty="radio.song_count === 0" />
        <slot></slot>
    </AppSheet>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink } from 'vue-router';
import AppSheet from './AppSheet.vue';
import MiniDisc from './MiniDisc.vue';
import RadioControls from './RadioControls.vue';
import { getRadioShellClass, joinArtistNames } from '../songDisplay.js';
import { useArtistsStore, useSongsStore } from '../stores/library.js';
import { usePlayerStore } from '../stores/player.js';

//The sheet of a radio in the list of the radios: its colour, its name and the song that is on it, with its dial
//and keys under the row; the slot goes under them. Nothing sounds in the browser from here
const props = defineProps({
    //A radio of stores/library.js
    radio: { type: Object, required: true },
    //What the head says at the right, already translated; null says its mode
    note: { type: String, default: null }
});

const { t } = useI18n();
const player = usePlayerStore();
const songs = useSongsStore();
const artists = useArtistsStore();

const shellClass = computed(function () {
    return getRadioShellClass(props.radio);
});

//Its playback as the server last said it; undefined until the first answer
const state = computed(function () {
    return player.states[props.radio.id];
});

//The song that is on, once the store has it
const song = computed(function () {
    if (state.value === undefined || state.value.song_id === null) {
        return undefined;
    }
    return songs.byId[state.value.song_id];
});

const isSounding = computed(function () {
    return state.value !== undefined && state.value.song_id !== null && !state.value.is_paused;
});

const title = computed(function () {
    if (state.value === undefined) {
        return t('app.loading');
    }
    if (state.value.song_id === null) {
        return t('radios.nothingInQueue');
    }
    return song.value === undefined ? '' : song.value.title;
});

//Its artists, and 'Paused' with them when it is paused
const subtitle = computed(function () {
    if (song.value === undefined) {
        return '';
    }
    const names = joinArtistNames(song.value, artists, t('app.library.unknownArtist'));
    if (state.value.is_paused) {
        return t('radios.pausedLine') + ' · ' + names;
    }
    return names;
});
</script>
