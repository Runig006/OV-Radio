<template>
    <div class="tab-data">
        <dl class="facts">
            <div v-if="song.duration !== null" class="fact">
                <dt>{{ t('app.songWindow.duration') }}</dt>
                <dd>{{ formatDuration(song.duration) }}</dd>
            </div>
            <div v-if="song.size !== null" class="fact">
                <dt>{{ t('app.songWindow.size') }}</dt>
                <dd>{{ formatSize(song.size) }}</dd>
            </div>
            <div v-if="qualityText !== ''" class="fact wide">
                <dt>{{ t('app.songWindow.quality') }}</dt>
                <dd>{{ qualityText }}</dd>
            </div>
            <div v-if="loudnessText !== null" class="fact wide">
                <dt>{{ t('app.songWindow.loudness') }}</dt>
                <dd>{{ loudnessText }}</dd>
            </div>
            <div class="fact">
                <dt>{{ t('app.songWindow.added') }}</dt>
                <dd>{{ formatApiDate(song.created_at, locale) }}</dd>
            </div>
            <div v-if="song.expires_at !== null && song.expires_at !== undefined" class="fact">
                <dt>{{ t('app.songWindow.expiresAt') }}</dt>
                <dd>{{ formatApiDateTime(song.expires_at, locale) }}</dd>
            </div>
            <div v-if="song.deleted_at !== null && song.deleted_at !== undefined" class="fact">
                <dt>{{ t('app.songWindow.deletedAt') }}</dt>
                <dd>{{ formatApiDate(song.deleted_at, locale) }}</dd>
            </div>
            <div class="fact">
                <dt>{{ t('app.songWindow.fileStatus') }}</dt>
                <dd>{{ t('radio.library.fileStatus.' + song.file_status) }}</dd>
            </div>
            <div class="fact">
                <dt>{{ t('app.songWindow.infoStatus') }}</dt>
                <dd>{{ t('radio.library.infoStatus.' + song.info_status) }}</dd>
            </div>
            <div v-if="song.block_meta" class="fact">
                <dt>{{ t('app.songWindow.blockMeta') }}</dt>
                <dd>{{ t('app.songWindow.blocked') }}</dd>
            </div>
        </dl>
        <ExternalLinks class="links" :external-ids="song.external_ids" />
    </div>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import ExternalLinks from './ExternalLinks.vue';
import { formatDuration } from '../songDisplay.js';
import { formatApiDate, formatApiDateTime } from '../utils.js';

//ReplayGain 2.0 measures the gain against this loudness
const REPLAYGAIN_REFERENCE_LUFS = -18;
const BYTES_IN_MEGABYTE = 1048576;

//The data tab of the song window: what the file is and where the song stands
const props = defineProps({
    song: {
        type: Object,
        required: true
    }
});

const { t, locale } = useI18n();

const qualityText = computed(function () {
    const value = props.song;
    const parts = [];
    if (value.bit_rate !== null) {
        parts.push(t('app.songWindow.bitRate', { rate: value.bit_rate }));
    }
    if (value.sampling_rate !== null) {
        parts.push(t('app.songWindow.samplingRate', { rate: value.sampling_rate }));
    }
    if (value.channel_count !== null) {
        parts.push(t('app.songWindow.channels', { count: value.channel_count }, value.channel_count));
    }
    return parts.join(' · ');
});

//The loudness the module measured and the gain that brings it to the reference; null until it is measured
const loudnessText = computed(function () {
    const gain = props.song.replaygain_track_gain;
    if (gain === null || gain === undefined) {
        return null;
    }
    const lufs = REPLAYGAIN_REFERENCE_LUFS - Number(gain);
    return t('app.songWindow.loudnessValue', {
        lufs: formatDecibels(lufs, 'auto'),
        gain: formatDecibels(Number(gain), 'exceptZero')
    });
});

//One decimal in the way of the language; sign says when the + goes in front
function formatDecibels(value, sign) {
    return value.toLocaleString(locale.value, {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
        signDisplay: sign
    });
}

function formatSize(bytes) {
    return (bytes / BYTES_IN_MEGABYTE).toFixed(1) + ' MB';
}
</script>
