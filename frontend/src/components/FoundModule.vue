<template>
    <div class="found-module">
        <p class="found-module-name">{{ name }}</p>
        <p v-if="error !== null" class="found-module-error">{{ error }}</p>
        <p v-else-if="songs.length === 0" class="found-module-empty">{{ t('radio.add.findNoSongs') }}</p>
        <ul v-else class="found-songs">
            <li v-for="(song, index) in songs" :key="index">
                <!-- The song, or what the parent makes of it -->
                <slot :song="song" :index="index">
                    <FoundSong :song="song" :is-library="isLibrary" />
                </slot>
            </li>
        </ul>
    </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
import FoundSong from './FoundSong.vue';

//The answer of one module to a search, or of the library: its name, then its songs one per row, or its error
defineProps({
    //Already translated
    name: {
        type: String,
        required: true
    },
    error: {
        type: String,
        default: null
    },
    songs: {
        type: Array,
        default: function () {
            return [];
        }
    },
    //The songs are the ones of the library
    isLibrary: {
        type: Boolean,
        default: false
    }
});

const { t } = useI18n();
</script>
