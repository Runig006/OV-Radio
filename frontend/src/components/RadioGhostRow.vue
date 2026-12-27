<template>
    <li class="queue-row ghost" :title="t('radios.ghost')">
        <div class="pick">
            <span class="place"><i class="fa-solid fa-ghost" aria-hidden="true"></i></span>
            <span class="row-disc" aria-hidden="true"></span>
            <span class="row-label">
                <span class="row-name">{{ ghost.title }}</span>
                <span class="row-sub">{{ ghost.artists.join(', ') }}</span>
            </span>
            <span class="facts">
                <span>{{ ghost.duration === null ? '' : formatDuration(ghost.duration) }}</span>
                <span class="origin">
                    <span class="ov-ring" aria-hidden="true"></span> {{ t('radios.ghostSearching') }}
                </span>
            </span>
        </div>
        <!-- The room of the keys of a song row, so the facts of a ghost line up with theirs -->
        <span class="btn-icon" aria-hidden="true"></span>
        <span v-if="hasDropRoom" class="btn-icon" aria-hidden="true"></span>
    </li>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
import { formatDuration } from '../songDisplay.js';

//A song the discover of a radio looks for, after the last song of its queue: a row like RadioSongRow, dashed, until the
//song it finds takes its place
defineProps({
    //{title, artists, duration} of the discover
    ghost: {
        type: Object,
        required: true
    },
    //The song rows have the key that takes them out: who edits the radio
    hasDropRoom: {
        type: Boolean,
        default: false
    }
});

const { t } = useI18n();
</script>
