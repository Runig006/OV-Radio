<template>
    <component :is="tag" :type="tag === 'button' ? 'button' : null" class="found-song">
        <span class="found-song-text">
            <span class="found-song-title">{{ song.title }}</span>
            <span class="found-song-facts">{{ hintFactsText(song) }}</span>
        </span>
        <span v-if="badgeText !== null" class="found-badge">{{ badgeText }}</span>
        <!-- What can be done with it: a key, the tick of the chosen one -->
        <slot></slot>
    </component>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { hintFactsText } from '../songDisplay.js';

//A song a search found: its title, its facts, and whether the library has it already or has it in the trash
const props = defineProps({
    song: {
        type: Object,
        required: true
    },
    //A song of the library itself, not one a module found
    isLibrary: {
        type: Boolean,
        default: false
    },
    //div, or button when picking it is what it does
    tag: {
        type: String,
        default: 'div'
    }
});

const { t } = useI18n();

const badgeText = computed(function () {
    if (props.song.deleted === true) {
        return t('radio.add.findInTrash');
    }
    if (props.isLibrary || (props.song.song_id ?? null) !== null) {
        return t('radio.add.findInLibrary');
    }
    return null;
});
</script>
