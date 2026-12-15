<template>
    <section class="logs-view">
        <AppSheet
            :title="t('app.logs.title')"
            icon="lines"
            :note="logs.total !== null ? t('app.logs.total', { total: logs.total }, logs.total) : null"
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

                <ol v-if="logs.entries.length > 0" class="entries">
                    <li
                        v-for="(entry, index) in logs.entries"
                        :key="logs.entries.length - index"
                        class="entry"
                        :class="entry.level.toLowerCase()"
                    >
                        <time class="time">{{ formatTime(entry.time) }}</time>
                        <span class="level">{{ entry.level }}</span>
                        <span class="logger">{{ entry.logger }}</span>
                        <pre class="message">{{ entry.message }}</pre>
                    </li>
                </ol>

                <p v-if="logs.total === 0" class="notice">
                    <span class="lcd-tag dim">{{ t('app.form.nothing') }}</span>
                    <span>{{ t('app.logs.empty') }}</span>
                </p>
                <div v-if="logs.error !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ getApiErrorText(logs.error) }}</span>
                    <button type="button" class="btn btn-primary" @click="logs.loadMore">{{ t('app.retry') }}</button>
                </div>
                <InfiniteScroll
                    :disabled="!logs.hasMore || logs.error !== null"
                    :loading="logs.isLoading"
                    @load-more="logs.loadMore"
                />
            </div>
        </AppSheet>
    </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';
import AppSheet from '../components/AppSheet.vue';
import GeneralInput from '../components/form/GeneralInput.vue';
import KeysInput from '../components/form/KeysInput.vue';
import SelectInput from '../components/form/SelectInput.vue';
import InfiniteScroll from '../components/InfiniteScroll.vue';
import { useLogsStore } from '../stores/logs.js';
import { getApiErrorText } from '../errorTexts.js';

//Wait for the typing to stop before asking the API
const SEARCH_DELAY_MS = 300;

const { t } = useI18n();
const route = useRoute();
const logs = useLogsStore();
const search = ref(logs.filters.search);
let searchTimer = null;

const fileOptions = computed(function () {
    const options = [];
    for (const file of logs.files) {
        options.push({ value: file.name, label: file.name });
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

onMounted(function () {
    logs.isOpen = true;
    logs.loadFiles();
    //A link from elsewhere opens a file: /settings/logs?file=musicbrainz.log
    const wanted = route.query.file;
    logs.setFilters(typeof wanted === 'string' && wanted !== '' ? { file: wanted } : {});
});

onUnmounted(function () {
    logs.isOpen = false;
    clearTimeout(searchTimer);
});

watch(search, scheduleSearch);

function scheduleSearch(value) {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
        logs.setFilters({ search: value.trim() });
    }, SEARCH_DELAY_MS);
}

//The API sends 2026-12-10T03:12:00 and the socket 2026-12-10 03:12:00,123: both shown the same way
function formatTime(time) {
    return time.replace('T', ' ').slice(0, 19);
}
</script>
