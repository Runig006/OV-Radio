<template>
    <AppDialog
        :model-value="modelValue"
        class="song-gain-dialog"
        :title="t('app.gain.title', { title: song.title })"
        @update:model-value="setOpen"
    >
        <!-- The players live only while it is open: closing it stops the sound -->
        <template v-if="modelValue">
            <p>{{ t('app.gain.text') }}</p>
            <SongGainPlayer ref="songPlayer" :key="song.id" :song="song" :gain="gain" @play="onSongPlay" />
            <div class="song-gain-field">
                <span class="song-gain-label">{{ t('app.gain.gainLabel') }}</span>
                <DialInput
                    v-model="gain"
                    name="songGain"
                    :min="-GAIN_LIMIT_DB"
                    :max="GAIN_LIMIT_DB"
                    :step="GAIN_STEP_DB"
                    :aria-label="t('app.gain.gainLabel')"
                />
            </div>
            <p v-if="isClipping" class="problem">{{ t('app.gain.clipping') }}</p>
            <div class="song-gain-field">
                <span class="song-gain-label">{{ t('app.gain.exampleLabel') }}</span>
                <SelectInput
                    v-model="example"
                    name="gainExample"
                    allow-empty
                    :simple-value="false"
                    value-by="id"
                    text-by="name"
                    :options="searchExamples"
                    :aria-label="t('app.gain.exampleLabel')"
                />
            </div>
            <template v-if="exampleSong !== null">
                <SongGainPlayer
                    ref="examplePlayer"
                    :key="exampleSong.id"
                    :song="exampleSong"
                    :gain="exampleSong.replaygain_track_gain"
                    @play="onExamplePlay"
                />
                <button type="button" class="btn btn-secondary song-gain-switch" @click="switchSong">
                    <i class="fa-solid fa-right-left" aria-hidden="true"></i>
                    {{ isExampleOn ? t('app.gain.toSong') : t('app.gain.toExample') }}
                </button>
            </template>
            <p v-if="sendError !== null" class="problem">{{ getApiErrorText(sendError) }}</p>
        </template>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('app.gain.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="!canSave"
                @click="saveGain"
            >
                <i class="fa-solid fa-check" aria-hidden="true"></i> {{ t('app.gain.confirm') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import AppDialog from './AppDialog.vue';
import SongGainPlayer from './SongGainPlayer.vue';
import DialInput from './form/DialInput.vue';
import { scrollRows } from '../api/crud.js';
import { getApiErrorText } from '../errorTexts.js';
import { CATALOG_FILE_STATUSES } from '../fileStatus.js';
import { joinArtistNames } from '../songDisplay.js';
import { convertGainToFactor } from '../songGain.js';
import { useArtistsStore, useSongsStore } from '../stores/library.js';

//The ends of the dial, in dB
const GAIN_LIMIT_DB = 24;
const GAIN_STEP_DB = 0.1;
//The most songs the search of the example gives at once
const MAX_EXAMPLES = 20;

const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The song whose gain is set
    song: {
        type: Object,
        required: true
    }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const songs = useSongsStore();
const artists = useArtistsStore();
const gain = ref(0);
//The song it is compared with, as an option of the select: it stays from one song to the next
const example = ref(null);
const songPlayer = ref(null);
const examplePlayer = ref(null);
//Which of the two sounds, or was the last one: the switch goes to the other
const isExampleOn = ref(false);
const isSending = ref(false);
const sendError = ref(null);

//The gain the song has saved; null when nobody measured it
const savedGain = computed(function () {
    const value = props.song.replaygain_track_gain;
    return value === null ? null : Number(value);
});

const exampleSong = computed(function () {
    if (example.value === null) {
        return null;
    }
    return songs.byId[example.value.id] ?? null;
});

const canSave = computed(function () {
    return !isSending.value && gain.value !== savedGain.value;
});

//The highest peak goes over the full scale with this gain; a song without a measured peak says nothing
const isClipping = computed(function () {
    const peak = props.song.replaygain_track_peak;
    return peak !== null && gain.value > 0 && Number(peak) * convertGainToFactor(gain.value) > 1;
});

//The dial starts at the gain of the song each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (!isOpen) {
        return;
    }
    gain.value = savedGain.value ?? 0;
    isExampleOn.value = false;
    sendError.value = null;
    if (example.value !== null && example.value.id === props.song.id) {
        example.value = null;
    }
});

function setOpen(value) {
    emit('update:modelValue', value);
}

//The songs of the library that have a file and match the text, without the one of the dialog
async function searchExamples(query) {
    const page = await scrollRows('songs', {
        search: query ?? '',
        filters: {
            file_statuses: CATALOG_FILE_STATUSES
        },
        sort: 'title',
        limit: MAX_EXAMPLES
    });
    const options = [];
    for (const row of page.items) {
        if (row.id === props.song.id) {
            continue;
        }
        const song = songs.put(row);
        const option = {
            id: song.id,
            name: song.title + ' · ' + joinArtistNames(song, artists, t('app.library.unknownArtist'))
        };
        options.push(option);
    }
    return options;
}

//Only one sounds at a time, and each one keeps its place
function onSongPlay() {
    isExampleOn.value = false;
    if (examplePlayer.value !== null) {
        examplePlayer.value.pausePlayback();
    }
}

function onExamplePlay() {
    isExampleOn.value = true;
    songPlayer.value.pausePlayback();
}

function switchSong() {
    if (isExampleOn.value) {
        songPlayer.value.startPlayback();
    } else {
        examplePlayer.value.startPlayback();
    }
}

//The backend writes the gain in the tags of the file by itself
async function saveGain() {
    isSending.value = true;
    sendError.value = null;
    const item = {
        id: props.song.id,
        replaygain_track_gain: gain.value
    };
    try {
        await songs.save([item]);
    } catch (error) {
        sendError.value = error;
        return;
    } finally {
        isSending.value = false;
    }
    setOpen(false);
}
</script>
