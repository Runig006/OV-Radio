<template>
    <section class="logs-view">
        <AppSheet :title="t('app.logs.title')" icon="lines">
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

                <div v-if="logs.error !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ errorText(logs.error) }}</span>
                    <button type="button" class="btn btn-primary" @click="logs.loadMore()">{{ t('app.retry') }}</button>
                </div>

                <DmsTable
                    class="log-table"
                    :data="logs.entries"
                    :columns="columns"
                    row-id-key="rowId"
                    ajax
                    :loading="logs.isLoading && logs.entries.length === 0"
                    :total="logs.entries.length"
                >
                    <template #topper><span></span></template>
                    <template #footer><span></span></template>
                </DmsTable>

                <InfiniteScroll
                    :disabled="!logs.hasMore || logs.error !== null"
                    :loading="logs.isLoading"
                    @load-more="logs.loadMore()"
                />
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
import InfiniteScroll from '../components/InfiniteScroll.vue';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import KeysInput from '../components/form/KeysInput.vue';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import DmsTable from '@doubledot/dmsc/components/table/table.vue';
import { useLogsStore } from '../stores/logs.js';

//Wait for the typing to stop before asking the backend
const SEARCH_DELAY_MS = 300;

const { t } = useI18n();
const route = useRoute();
//The store loads the entries: the files and the filters live there, so they stay as they were left
const logs = useLogsStore();
const search = ref(logs.filters.search);
let searchTimer = null;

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
        logs.setFilters({ file: value });
    }
});

const level = computed({
    get: function () {
        return logs.filters.level;
    },
    set: function (value) {
        logs.setFilters({ level: value });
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

//The detail is shown as the backend wrote it
function errorText(requestError) {
    const detail = typeof requestError.detail === 'string' ? requestError.detail : JSON.stringify(requestError.detail);
    return requestError.statusCode + ': ' + detail;
}

watch(search, function (value) {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
        logs.setFilters({ search: value.trim() });
    }, SEARCH_DELAY_MS);
});

onMounted(async function () {
    //A link from elsewhere opens a file: /settings/logs?file=youtube_downloader.log
    const wanted = route.query.file;
    if (typeof wanted === 'string' && wanted !== '') {
        logs.filters.file = wanted;
    }
    await logs.loadFiles();
    //The file of the app may not exist yet: the newest one is shown then
    const names = logs.files.map(function (item) {
        return item.name;
    });
    if (names.length > 0 && !names.includes(logs.filters.file)) {
        logs.filters.file = names[0];
    }
    logs.reset();
    logs.loadMore();
});

onUnmounted(function () {
    clearTimeout(searchTimer);
});
</script>
