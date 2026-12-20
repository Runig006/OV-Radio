<template>
    <aside class="song-filters" :class="{ open: isOpen }" :aria-label="t('browse.filters')">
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
                    <button v-if="count > 0" type="button" class="btn btn-danger" @click="clearFilters">
                        <i class="fa-solid fa-xmark" aria-hidden="true"></i> {{ t('browse.clearFilters') }}
                    </button>
                    <SelectInput
                        v-for="pick in PICKS"
                        :key="pick.name"
                        :model-value="pickedRows(pick)"
                        :name="'filter-' + pick.kind"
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
                    <div class="years">
                        <GeneralInput v-model="fromText" name="filter-from-year" type="number" label="browse.fromYear" />
                        <GeneralInput v-model="toText" name="filter-to-year" type="number" label="browse.toYear" />
                    </div>
                </div>
                <details v-for="group in GROUPS" :key="group.label" class="group" :open="group.isOpen">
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
import { FILE_STATUS } from '../fileStatus.js';
import { INFO_STATUS } from '../infoStatus.js';

//How many rows a picker shows when its text is typed
const SUGGESTIONS = 20;
//Wait for the typing to stop before filtering
const YEAR_DELAY_MS = 300;
//The rows of the library that match the text typed, searched by the backend
function makeSearch(kind) {
    return function (query) {
        return useEntityStore(kind).search(query ?? '', SUGGESTIONS);
    };
}
//What is searched and picked, several at once: each one keeps its picked ids under its name
const PICKS = [
    {
        name: 'artist_ids',
        kind: 'artists',
        label: 'browse.artists',
        search: makeSearch('artists')
    },
    {
        name: 'album_ids',
        kind: 'albums',
        label: 'browse.albums',
        search: makeSearch('albums')
    },
    {
        name: 'genre_ids',
        kind: 'genres',
        label: 'browse.genres',
        search: makeSearch('genres')
    }
];
//SongOrigin of the backend (ov_radio/models/song.py)
const SONG_ORIGIN = {
    UPLOAD: 1,
    PLAYLIST: 2,
    ADDITION: 3
};
//The check boxes, each one a filter; an item with values adds them to the list of its filter
const GROUPS = [
    {
        label: 'browse.groups.kind',
        isOpen: true,
        items: [
            {
                name: 'single',
                label: 'browse.single'
            },
            {
                name: 'with_variant',
                label: 'browse.withVariant'
            },
            {
                name: 'temporary',
                label: 'browse.temporary'
            },
            {
                name: 'blocked',
                label: 'browse.blocked'
            }
        ]
    },
    {
        label: 'browse.groups.missing',
        isOpen: true,
        items: [
            {
                name: 'without_artist',
                label: 'browse.withoutArtist'
            },
            {
                name: 'without_genre',
                label: 'browse.withoutGenre'
            },
            {
                name: 'without_year',
                label: 'browse.withoutYear'
            },
            {
                name: 'without_cover',
                label: 'browse.withoutCover'
            },
        ]
    },
    {
        label: 'browse.groups.origin',
        isOpen: false,
        items: [
            {
                name: 'origins',
                values: [SONG_ORIGIN.ADDITION],
                label: 'browse.origins.addition'
            },
            {
                name: 'origins',
                values: [SONG_ORIGIN.UPLOAD],
                label: 'browse.origins.upload'
            },
            {
                name: 'origins',
                values: [SONG_ORIGIN.PLAYLIST],
                label: 'browse.origins.playlist'
            }
        ]
    },
    {
        label: 'browse.groups.fileStatus',
        isOpen: false,
        items: [
            {
                name: 'file_statuses',
                values: [FILE_STATUS.PENDING],
                label: 'radio.library.fileStatus.1'
            },
            {
                name: 'file_statuses',
                values: [FILE_STATUS.DOWNLOADING],
                label: 'radio.library.fileStatus.2'
            },
            {
                name: 'file_statuses',
                values: [FILE_STATUS.PLACED],
                label: 'radio.library.fileStatus.3'
            },
            {
                name: 'file_statuses',
                values: [FILE_STATUS.ALTERED],
                label: 'radio.library.fileStatus.4'
            },
            {
                name: 'file_statuses',
                values: [FILE_STATUS.FAILED],
                label: 'radio.library.fileStatus.5'
            },
            {
                name: 'file_statuses',
                values: [FILE_STATUS.MISSING],
                label: 'radio.library.fileStatus.6'
            },
            {
                name: 'file_statuses',
                values: [FILE_STATUS.REQUESTED],
                label: 'radio.library.fileStatus.7'
            }
        ]
    },
    {
        label: 'browse.groups.infoStatus',
        isOpen: true,
        items: [
            {
                name: 'info_statuses',
                values: [INFO_STATUS.PENDING],
                label: 'radio.library.infoStatus.1'
            },
            {
                name: 'info_statuses',
                values: [INFO_STATUS.TAGGED],
                label: 'radio.library.infoStatus.2'
            },
            {
                name: 'info_statuses',
                values: [INFO_STATUS.FAILED],
                label: 'radio.library.infoStatus.3'
            },
            {
                name: 'info_statuses',
                values: [INFO_STATUS.UNSURE],
                label: 'radio.library.infoStatus.4'
            }
        ]
    }
];
//Every key of the query that is a filter; a filter that is off is null
const FILTER_KEYS = [
    'artist_ids',
    'album_ids',
    'genre_ids',
    'single',
    'with_variant',
    'temporary',
    'blocked',
    'without_artist',
    'without_genre',
    'without_year',
    'without_cover',
    'origins',
    'file_statuses',
    'info_statuses',
    'from_year',
    'to_year'
];
//A filter turns off the ones it cannot live with: an artist picked and "no artist" give nothing
const OPPOSITES = {
    artist_ids: ['without_artist'],
    without_artist: ['artist_ids'],
    album_ids: ['single'],
    single: ['album_ids'],
    genre_ids: ['without_genre'],
    without_genre: ['genre_ids'],
    from_year: ['without_year'],
    to_year: ['without_year'],
    without_year: ['from_year', 'to_year']
};

//The filters of the songs beside their list. It keeps nothing of its own: the query of the list says what is on, and
//every change goes up as the keys that change; a filter that is off is null
const props = defineProps({
    //The query of the list of songs
    query: { type: Object, required: true }
});
const emit = defineEmits(['change']);

const { t } = useI18n();
//Only on a narrow screen: there the panel waits behind its button
const isOpen = ref(false);
//The years as typed, and the timer that waits for the typing to stop
const fromText = ref(yearTextOf(props.query.from_year));
const toText = ref(yearTextOf(props.query.to_year));
let yearTimer = null;

//How many filters are on
const count = computed(function () {
    let total = 0;
    for (const name of FILTER_KEYS) {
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

//The years wait for the typing to stop, like the search does
watch(function () {
    return [fromText.value, toText.value];
}, function () {
    clearTimeout(yearTimer);
    yearTimer = setTimeout(function () {
        applyYears();
    }, YEAR_DELAY_MS);
});

//A year that changes in the query goes to its text, unless the text already says it: a half typed year stays
watch(function () {
    return [props.query.from_year, props.query.to_year];
}, function () {
    if (yearOf(fromText.value) !== (props.query.from_year ?? null)) {
        fromText.value = yearTextOf(props.query.from_year);
    }
    if (yearOf(toText.value) !== (props.query.to_year ?? null)) {
        toText.value = yearTextOf(props.query.to_year);
    }
});

onBeforeUnmount(function () {
    clearTimeout(yearTimer);
});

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

function isOn(item) {
    if (item.values === undefined) {
        return props.query[item.name] === true;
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
        changes[item.name] = props.query[item.name] === true ? null : true;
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
        if (changes[name] === null || OPPOSITES[name] === undefined) {
            continue;
        }
        for (const other of OPPOSITES[name]) {
            all[other] = null;
        }
    }
    emit('change', all);
}

function clearFilters() {
    const changes = {};
    for (const name of FILTER_KEYS) {
        changes[name] = null;
    }
    fromText.value = '';
    toText.value = '';
    emit('change', changes);
}

function applyYears() {
    const from = yearOf(fromText.value);
    const to = yearOf(toText.value);
    if (from !== (props.query.from_year ?? null) || to !== (props.query.to_year ?? null)) {
        applyChanges({
            from_year: from,
            to_year: to
        });
    }
}

//Only a whole year from 1000 to 9999 is sent; anything else leaves the filter out
function yearOf(value) {
    const text = String(value).trim();
    const pattern = /^\d{4}$/;
    if (!pattern.test(text)) {
        return null;
    }
    const year = Number(text);
    if (year < 1000) {
        return null;
    }
    return year;
}

function yearTextOf(year) {
    if (year === null || year === undefined) {
        return '';
    }
    return String(year);
}
</script>
