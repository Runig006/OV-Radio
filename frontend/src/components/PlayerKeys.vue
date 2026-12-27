<template>
    <div class="player-keys">
        <IconButton
            icon="backward-step"
            :label="previousText"
            is-icon-only
            :disabled="isMoveDisabled"
            @click="emit('previous')"
        />
        <PlayButton
            :class="{ blocked: isBlocked }"
            :is-playing="isPlaying"
            :play-text="playText"
            :pause-text="pauseText"
            :disabled="isPlayDisabled"
            @click="emit('toggle')"
        />
        <IconButton
            icon="forward-step"
            :label="nextText"
            is-icon-only
            :disabled="isMoveDisabled"
            @click="emit('next')"
        />
    </div>
</template>

<script setup>
import IconButton from './IconButton.vue';
import PlayButton from './PlayButton.vue';

//The keys of a player: the song before, play or pause, and the next one. The texts are already translated
defineProps({
    isPlaying: {
        type: Boolean,
        default: false
    },
    playText: {
        type: String,
        required: true
    },
    pauseText: {
        type: String,
        required: true
    },
    previousText: {
        type: String,
        required: true
    },
    nextText: {
        type: String,
        required: true
    },
    isMoveDisabled: {
        type: Boolean,
        default: false
    },
    isPlayDisabled: {
        type: Boolean,
        default: false
    },
    //The browser keeps the sound mute until a click: the play key says so
    isBlocked: {
        type: Boolean,
        default: false
    }
});
const emit = defineEmits(['previous', 'toggle', 'next']);
</script>
