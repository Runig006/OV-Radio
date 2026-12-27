<template>
    <div class="sort-tiles" role="group" :aria-label="title">
        <div class="sort-tiles-fields">
            <span class="sort-tiles-title">{{ title }}</span>
            <button
                v-for="option in fields"
                :key="option.value"
                type="button"
                class="btn action-tile small"
                :class="option.value === field ? 'btn-primary' : 'btn-secondary'"
                :aria-pressed="option.value === field ? 'true' : 'false'"
                :title="option.label"
                @click="pickField(option.value)"
            >
                <i class="fa-solid" :class="'fa-' + option.icon" aria-hidden="true"></i>
                <span class="action-tile-label">{{ option.label }}</span>
            </button>
        </div>
        <button
            type="button"
            class="btn btn-secondary action-tile small"
            :title="directionText"
            @click="toggleDirection"
        >
            <i
                class="fa-solid"
                :class="isAscending ? 'fa-arrow-down-short-wide' : 'fa-arrow-down-wide-short'"
                aria-hidden="true"
            ></i>
            <span class="action-tile-label">{{ directionText }}</span>
        </button>
    </div>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';

//The sort of a list as a line of tiles: one per field, the one it sorts by lit, and the direction at the end. Pressing
//the lit one again turns the direction round, as the head of a table
const props = defineProps({
    //The field it sorts by: v-model:field
    field: {
        type: String,
        required: true
    },
    //asc or desc: v-model:direction
    direction: {
        type: String,
        default: 'asc'
    },
    //[{ value, icon, label }]
    fields: {
        type: Array,
        required: true
    }
});
const emit = defineEmits(['update:field', 'update:direction']);

const { t } = useI18n();
const title = computed(function () {
    return t('app.library.sort');
});

const isAscending = computed(function () {
    return props.direction !== 'desc';
});

const directionText = computed(function () {
    return isAscending.value ? t('app.library.ascending') : t('app.library.descending');
});

function pickField(value) {
    if (value === props.field) {
        toggleDirection();
        return;
    }
    emit('update:field', value);
}

function toggleDirection() {
    emit('update:direction', isAscending.value ? 'desc' : 'asc');
}
</script>
