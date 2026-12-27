<template>
    <span class="entity-row-info" :class="{ 'is-cut': isCut }">
        <span class="picture" :class="{ contain: kind === 'albums' }">
            <img v-if="picture !== null" :src="picture" alt="">
            <i v-else class="fa-solid" :class="'fa-' + ICONS[kind]" aria-hidden="true"></i>
        </span>
        <span class="text">
            <!-- The name, or a link or a key with it -->
            <slot name="name">
                <span class="name">{{ nameOfRow(kind, row) }}</span>
            </slot>
            <span class="subtitle">{{ subtitleOfRow(kind, row, t) }}</span>
            <span v-if="hasAliases && (row.aliases ?? []).length > 0" class="aliases">
                {{ t('groups.duplicates.aliases', { aliases: row.aliases.join(', ') }) }}
            </span>
        </span>
    </span>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { nameOfRow, pictureOfRow, subtitleOfRow } from '../rowTexts.js';

//What a row without a picture shows
const ICONS = {
    artists: 'user',
    albums: 'compact-disc',
    songs: 'music',
    genres: 'tag'
};

//A song, artist, album or genre in one short block: its picture, its name and what tells two of one name apart
const props = defineProps({
    //songs, artists, albums or genres
    kind: {
        type: String,
        required: true
    },
    row: {
        type: Object,
        required: true
    },
    //Its other names too
    hasAliases: {
        type: Boolean,
        default: false
    },
    //The lines are cut at the end of the room instead of wrapping
    isCut: {
        type: Boolean,
        default: false
    }
});

const { t } = useI18n();

const picture = computed(function () {
    return pictureOfRow(props.kind, props.row);
});
</script>
