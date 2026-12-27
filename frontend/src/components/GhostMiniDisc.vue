<template>
    <div class="mini-disc ghost-mini-disc" :class="shellClass">
        <div class="disc">
            <span class="ov-record"></span>
        </div>
        <span class="shutter"></span>
        <span v-if="isQueued" class="tag tagging">{{ t('groups.ghosts.queued') }}</span>
        <div class="label">
            <span class="title">{{ ghost.title }}</span>
            <span class="subtitle">{{ subtitle }}</span>
        </div>
        <span class="gloss" aria-hidden="true"></span>
    </div>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { formatDuration, getShellClass } from '../songDisplay.js';

//The front of a MiniDisc for a song the library does not have: the disc with no cover, and on the label its title, its
//artists and its length as its module gives them. A ghost has no id: the page says which shell it takes
const props = defineProps({
    //A song hint of a module: title, artists, album, duration
    ghost: {
        type: Object,
        required: true
    },
    //The number that picks the shell of the palette
    shell: {
        type: Number,
        default: 0
    },
    //Sent to the queue already: the tag says so
    isQueued: {
        type: Boolean,
        default: false
    }
});

const { t } = useI18n();

const shellClass = computed(function () {
    return getShellClass(props.shell);
});

const subtitle = computed(function () {
    const parts = [];
    if (props.ghost.artists.length > 0) {
        parts.push(props.ghost.artists.join(', '));
    } else {
        parts.push(t('app.library.unknownArtist'));
    }
    if (props.ghost.duration !== null) {
        parts.push(formatDuration(props.ghost.duration));
    }
    return parts.join(' · ');
});
</script>
