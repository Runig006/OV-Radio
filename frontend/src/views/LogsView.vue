<template>
    <section class="logs-view">
        <AppSheet
            :title="t('app.logs.title')"
            icon="lines"
            :note="total !== null ? t('app.logs.total', { total: total }, total) : null"
        >
            <div class="body">
                <div class="filters">
                    <SelectInput
                        v-model="file"
                        name="file"
                        :aria-label="t('app.logs.file')"
                        :style="{ classes: 'file' }"
                        :options="fileOptions"
                    />
                    <KeysInput
                        v-model="level"
                        name="level"
                        :aria-label="t('app.logs.level')"
                        :options="levelOptions"
                    />
                    <GeneralInput
                        v-model="search"
                        name="search"
                        :aria-label="t('app.logs.search')"
                        :placeholder="t('app.logs.search')"
                        :style="{ classes: 'search' }"
                    />
                </div>

                <div v-if="error !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ errorText(error) }}</span>
                    <button type="button" class="btn btn-primary" @click="load">{{ t('app.retry') }}</button>
                </div>

                <DmsTable
                    ref="table"
                    class="log-table"
                    :data="rows"
                    :columns="columns"
                    row-id-key="rowId"
                    ajax
                    :loading="isLoading"
                    :total="total ?? 0"
                    :page-size-options="PAGE_SIZES"
                    pagination-mode="window"
                    @update:pagination="onPagination"
                >
                    <template #topper><span></span></template>
                </DmsTable>
            </div>
        </AppSheet>
    </section>
</template>

<script setup>
import { computed, h, onMounted, onUnmounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';
import AppSheet from '../components/AppSheet.vue';
import FoldedText from '../components/FoldedText.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import KeysInput from '../components/form/KeysInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import DmsTable from '@doubledot/dmsc/components/table/table.vue';
import { getLogEntries } from '../api/logs.js';
import { useLogsStore } from '../stores/logs.js';

//The log files of the backend on the vendored table: a file, a minimum level and a search, paged by the backend
//(QUERY /logs/scroll answers a stretch of entries, newest first, and the total)
const PAGE_SIZES = [50, 100, 200];
//Wait for the typing to stop before asking the backend
const SEARCH_DELAY_MS = 300;

const { t } = useI18n();
const route = useRoute();
//The files and the filters live in the store, so they stay as they were left
const logs = useLogsStore();
const table = ref(null);
const search = ref(logs.filters.search);
const rows = ref([]);
const total = ref(null);
const isLoading = ref(false);
const error = ref(null);
const pageIndex = ref(0);
const pageSize = ref(PAGE_SIZES[0]);
let searchTimer = null;
//Only the last request counts
let requestNumber = 0;

const fileOptions = computed(function () {
    const options = [];
    for (const item of logs.files) {
        options.push({ value: item.name, label: item.name });
    }
    return options;
});

const levelOptions = computed(function () {
    const options = [];
    for (const level of logs.levels) {
        options.push({ value: level, label: t('app.logs.levels.' + level.toLowerCase()) });
    }
    return options;
});

const file = computed({
    get: function () {
        return logs.filters.file;
    },
    set: function (value) {
        logs.filters.file = value;
        restart();
    }
});

const level = computed({
    get: function () {
        return logs.filters.level;
    },
    set: function (value) {
        logs.filters.level = value;
        restart();
    }
});

//The API sends 2026-12-10T03:12:00: shown as 2026-12-10 03:12:00
function formatTime(time) {
    return time.replace('T', ' ').slice(0, 19);
}

const columns = computed(function () {
    return [
    {
        accessorKey: 'time',
        header: t('radio.logs.columns.time'),
        enableSorting: false,
        cell: function (info) {
            return formatTime(info.getValue());
        }
    },
    {
        accessorKey: 'level',
        header: t('radio.logs.columns.level'),
        enableSorting: false,
        cell: function (info) {
            return h('span', { class: 'log-level ' + info.getValue().toLowerCase() }, info.getValue());
        }
    },
    { accessorKey: 'logger', header: t('radio.logs.columns.logger'), enableSorting: false },
    {
        accessorKey: 'message',
        header: t('radio.logs.columns.message'),
        enableSorting: false,
        cell: function (info) {
            return h(FoldedText, { class: 'log-message', text: info.getValue() });
        }
    }
    ];
});

async function load() {
    const number = requestNumber + 1;
    requestNumber = number;
    isLoading.value = true;
    error.value = null;
    try {
        const stretch = await getLogEntries({
            file: logs.filters.file,
            level: logs.filters.level,
            search: logs.filters.search,
            offset: pageIndex.value * pageSize.value,
            limit: pageSize.value
        });
        if (number !== requestNumber) {
            return;
        }
        const offset = stretch.meta.offset;
        rows.value = stretch.data.map(function (entry, index) {
            return { ...entry, rowId: offset + index };
        });
        total.value = stretch.meta.total;
    } catch (requestError) {
        if (number === requestNumber) {
            error.value = requestError;
            rows.value = [];
        }
    } finally {
        if (number === requestNumber) {
            isLoading.value = false;
        }
    }
}

//A filter changed: back to the first page; the table tells when its page moved, otherwise it is loaded here
function restart() {
    if (pageIndex.value !== 0 && table.value !== null) {
        table.value.api.setPageIndex(0);
        return;
    }
    load();
}

function onPagination(next) {
    pageIndex.value = next.pageIndex;
    pageSize.value = next.pageSize;
    load();
}

//The detail is shown as the backend wrote it
function errorText(requestError) {
    const detail = typeof requestError.detail === 'string' ? requestError.detail : JSON.stringify(requestError.detail);
    return requestError.statusCode + ': ' + detail;
}

watch(search, function (value) {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
        logs.filters.search = value.trim();
        restart();
    }, SEARCH_DELAY_MS);
});

onMounted(async function () {
    //A link from elsewhere opens a file: /settings/logs?file=youtube_downloader.log
    const wanted = route.query.file;
    if (typeof wanted === 'string' && wanted !== '') {
        logs.filters.file = wanted;
    }
    try {
        await logs.loadFiles();
    } catch (requestError) {
        error.value = requestError;
        return;
    }
    //The file of the app may not exist yet: the newest one is shown then
    const names = logs.files.map(function (item) {
        return item.name;
    });
    if (names.length > 0 && !names.includes(logs.filters.file)) {
        logs.filters.file = names[0];
    }
    load();
});

onUnmounted(function () {
    clearTimeout(searchTimer);
});
</script>
