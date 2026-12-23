<template>
    <div class="merge-sides">
        <div class="sides" :role="selectable ? 'group' : null" :aria-label="selectable ? t('groups.merge.whoStays') : null">
            <component
                :is="selectable ? 'button' : 'div'"
                v-for="row in rows"
                :key="row.id"
                :type="selectable ? 'button' : null"
                class="side"
                :class="[roleOf(row), { selectable: selectable }]"
                :aria-pressed="selectable ? String(row.id === keptId) : null"
                @click="pick(row)"
            >
                <span class="tag">
                    <i :class="'fa-solid ' + (roleOf(row) === 'kept' ? 'fa-check' : 'fa-trash-can')" aria-hidden="true"></i>
                    {{ t('groups.duplicates.' + roleOf(row)) }}
                </span>
                <span class="info">
                    <span v-if="kind !== 'genres'" class="picture" :class="{ contain: kind === 'albums' }">
                        <img v-if="pictureOfRow(kind, row)" :src="pictureOfRow(kind, row)" alt="">
                        <i v-else :class="'fa-solid ' + ICONS[kind]" aria-hidden="true"></i>
                    </span>
                    <span class="text">
                        <span class="name">{{ nameOfRow(kind, row) }}</span>
                        <span class="subtitle">{{ subtitleOfRow(kind, row, t) }}</span>
                        <span v-if="(row.aliases ?? []).length > 0" class="aliases">
                            {{ t('groups.duplicates.aliases', { aliases: row.aliases.join(', ') }) }}
                        </span>
                    </span>
                </span>
            </component>
        </div>
        <p class="moves">{{ t('groups.duplicates.moves.' + kind) }}</p>
    </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
import { nameOfRow, pictureOfRow, subtitleOfRow } from '../rowTexts.js';

//The two rows of a merge, the one that stays and the one that goes, with what tells them apart, and what the merge
//moves for the kind. Selectable: clicking a row makes it the one that stays
const ICONS = {
    artists: 'fa-user',
    albums: 'fa-compact-disc',
    songs: 'fa-music'
};

const props = defineProps({
    //artists, albums, songs or genres
    kind: { type: String, required: true },
    //The two rows, in the order they are shown
    rows: { type: Array, required: true },
    //The id of the one that stays
    keptId: { type: Number, required: true },
    selectable: { type: Boolean, default: false }
});
const emit = defineEmits(['keep']);

const { t } = useI18n();

function roleOf(row) {
    return row.id === props.keptId ? 'kept' : 'gone';
}

function pick(row) {
    if (props.selectable) {
        emit('keep', row.id);
    }
}
</script>
