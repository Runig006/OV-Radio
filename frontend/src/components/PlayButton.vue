<template>
    <IconButton
        class="play"
        :icon="isPlaying ? 'pause' : 'play'"
        :label="isPlaying ? pauseText : playText"
        :variant="variant"
        is-icon-only
    />
</template>

<script setup>
import IconButton from './IconButton.vue';

//The square key that plays and pauses; the texts are already translated. disabled and the click go to the key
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
    variant: {
        type: String,
        default: 'primary'
    }
});
</script>
