<template>
    <aside class="list-filters" :class="{ open: isOpen }" :aria-label="t('browse.filters')">
        <button
            type="button"
            class="btn btn-secondary opener"
            :aria-expanded="isOpen ? 'true' : 'false'"
            @click="isOpen = !isOpen"
        >
            <i class="fa-solid fa-filter" aria-hidden="true"></i> {{ openerText }}
        </button>
        <AppSheet class="panel" :title="t('browse.filters')" icon="sliders" :note="countText">
            <div class="scroll">
                <div class="picks">
                    <GeneralInput v-model="searchText" name="search" label="app.library.search" />
                    <!-- What the page puts under the search, its sort -->
                    <slot />
                    <button v-if="count > 0" type="button" class="btn btn-danger" @click="clearFilters">
                        <i class="fa-solid fa-xmark" aria-hidden="true"></i> {{ t('browse.clearFilters') }}
                    </button>
                    <SelectInput
                        v-for="pick in config.picks"
                        :key="pick.name"
                        :model-value="pickedRows(pick)"
                        :name="'filter-' + pick.name"
                        :label="pick.label"
                        multiple
                        allow-empty
                        teleport
                        :simple-value="false"
                        value-by="id"
                        text-by="name"
                        :options="pick.search"
                        @update:model-value="setPicked(pick, $event)"
                    />
                    <div
                        v-for="range in config.ranges"
                        :key="range.from"
                        class="range"
                        role="group"
                        :aria-label="t(range.label)"
                    >
                        <p class="title">{{ t(range.label) }}</p>
                        <GeneralInput
                            v-model="rangeTexts[range.from]"
                            :name="'filter-' + range.from"
                            type="number"
                            label="browse.from"
                        />
                        <GeneralInput
                            v-model="rangeTexts[range.to]"
                            :name="'filter-' + range.to"
                            type="number"
                            label="browse.to"
                        />
                    </div>
                    <SelectInput
                        v-for="choice in config.choices"
                        :key="choice.name"
                        :model-value="query[choice.name] ?? null"
                        :name="'filter-' + choice.name"
                        :label="choice.label"
                        allow-empty
                        teleport
                        :options="optionsOf(choice)"
                        @update:model-value="setChoice(choice, $event)"
                    />
                </div>
                <details v-for="group in config.groups" :key="group.label" class="group" :open="group.isOpen">
                    <summary>{{ t(group.label) }}</summary>
                    <label v-for="item in group.items" :key="item.label" class="choice">
                        <input type="checkbox" :checked="isOn(item)" @change="toggleItem(item)">
                        {{ t(item.label) }}
                    </label>
                </details>
            </div>
        </AppSheet>
    </aside>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from './AppSheet.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { useEntityStore } from '../stores/library.js';

//Wait for the typing to stop before searching or filtering
const TYPING_DELAY_MS = 300;

//The search and filters of a list, in the left side of its page. It keeps nothing of its own: the search and the
//query of the list say what is on, a new search goes up as its text and every change of the filters as the keys that
//change; a filter that is off is null
const props = defineProps({
    //What can be filtered, one entry of LIST_FILTERS (listFilters.js)
    config: { type: Object, required: true },
    //The filters of the list
    query: { type: Object, required: true },
    //The text searched
    search: { type: String, required: true }
});
const emit = defineEmits(['change', 'search']);

const { t } = useI18n();
//Only on a narrow screen: there the panel waits behind its button
const isOpen = ref(false);
//The search and the ranges as typed, and the timer that waits for the typing to stop
const searchText = ref(props.search);
const rangeTexts = ref(readRangeTexts());
let typingTimer = null;

//Every key of the query that is a filter of this list
const filterKeys = computed(function () {
    const keys = [];
    for (const pick of props.config.picks) {
        keys.push(pick.name);
    }
    for (const range of props.config.ranges) {
        keys.push(range.from);
        keys.push(range.to);
    }
    for (const choice of props.config.choices) {
        keys.push(choice.name);
    }
    for (const group of props.config.groups) {
        for (const item of group.items) {
            if (!keys.includes(item.name)) {
                keys.push(item.name);
            }
        }
    }
    return keys;
});

//How many filters are on
const count = computed(function () {
    let total = 0;
    for (const name of filterKeys.value) {
        const value = props.query[name];
        if (value !== null && value !== undefined) {
            total += 1;
        }
    }
    return total;
});

const countText = computed(function () {
    if (count.value === 0) {
        return null;
    }
    return String(count.value);
});

const openerText = computed(function () {
    if (count.value === 0) {
        return t('browse.filters');
    }
    return t('browse.filters') + ' (' + count.value + ')';
});

watch([searchText, rangeTexts], function () {
    clearTimeout(typingTimer);
    typingTimer = setTimeout(function () {
        applyTyping();
    }, TYPING_DELAY_MS);
}, { deep: true });

//A search that changes from outside goes to its box, unless the box already says it
watch(function () {
    return props.search;
}, function (value) {
    if (searchText.value.trim() !== value) {
        searchText.value = value;
    }
});

//A range that changes in the query goes to its text, unless the text already says it: a half typed one stays
watch(function () {
    return readRangeValues();
}, function () {
    for (const range of props.config.ranges) {
        for (const name of [range.from, range.to]) {
            if (range.parse(rangeTexts.value[name]) !== (props.query[name] ?? null)) {
                rangeTexts.value[name] = range.format(props.query[name]);
            }
        }
    }
});

onBeforeUnmount(function () {
    clearTimeout(typingTimer);
});

function readRangeTexts() {
    const texts = {};
    for (const range of props.config.ranges) {
        texts[range.from] = range.format(props.query[range.from]);
        texts[range.to] = range.format(props.query[range.to]);
    }
    return texts;
}

function readRangeValues() {
    const values = [];
    for (const range of props.config.ranges) {
        values.push(props.query[range.from]);
        values.push(props.query[range.to]);
    }
    return values;
}

//The ids a filter holds in the query, none when it is off
function valuesOf(name) {
    return props.query[name] ?? [];
}

//The rows of the picked ids, in their order; an id the store does not have yet is left out until it comes
function pickedRows(pick) {
    const store = useEntityStore(pick.kind);
    const rows = [];
    for (const id of valuesOf(pick.name)) {
        if (store.byId[id] !== undefined) {
            rows.push(store.byId[id]);
        }
    }
    return rows;
}

function setPicked(pick, rows) {
    const ids = [];
    for (const row of rows) {
        ids.push(row.id);
    }
    const changes = {};
    changes[pick.name] = ids.length > 0 ? ids : null;
    applyChanges(changes);
}

function optionsOf(choice) {
    const options = [];
    for (const value of choice.values) {
        options.push({
            value: value,
            label: t(choice.optionLabel, { count: value }, value)
        });
    }
    return options;
}

function setChoice(choice, value) {
    const changes = {};
    changes[choice.name] = value;
    applyChanges(changes);
}

//What a check box puts in its filter; a function is read when it is asked
function readItemValue(item) {
    if (typeof item.value === 'function') {
        return item.value();
    }
    return item.value;
}

function isOn(item) {
    if (item.values === undefined) {
        return props.query[item.name] === readItemValue(item);
    }
    const current = valuesOf(item.name);
    for (const value of item.values) {
        if (!current.includes(value)) {
            return false;
        }
    }
    return true;
}

function toggleItem(item) {
    const changes = {};
    if (item.values === undefined) {
        changes[item.name] = isOn(item) ? null : readItemValue(item);
        applyChanges(changes);
        return;
    }
    const others = [];
    for (const value of valuesOf(item.name)) {
        if (!item.values.includes(value)) {
            others.push(value);
        }
    }
    if (isOn(item)) {
        changes[item.name] = others.length > 0 ? others : null;
    } else {
        changes[item.name] = others.concat(item.values);
    }
    applyChanges(changes);
}

//The filters that turn others off go up as null with the changes
function applyChanges(changes) {
    const all = Object.assign({}, changes);
    for (const name of Object.keys(changes)) {
        if (changes[name] === null || props.config.opposites[name] === undefined) {
            continue;
        }
        for (const other of props.config.opposites[name]) {
            all[other] = null;
        }
    }
    emit('change', all);
}

function clearFilters() {
    const changes = {};
    for (const name of filterKeys.value) {
        changes[name] = null;
    }
    for (const name of Object.keys(rangeTexts.value)) {
        rangeTexts.value[name] = '';
    }
    emit('change', changes);
}

//The search and the ranges typed go up once the typing stops, only what changed
function applyTyping() {
    const text = searchText.value.trim();
    if (text !== props.search) {
        emit('search', text);
    }
    const changes = {};
    let hasChanges = false;
    for (const range of props.config.ranges) {
        for (const name of [range.from, range.to]) {
            const value = range.parse(rangeTexts.value[name]);
            if (value !== (props.query[name] ?? null)) {
                changes[name] = value;
                hasChanges = true;
            }
        }
    }
    if (hasChanges) {
        applyChanges(changes);
    }
}
</script>
