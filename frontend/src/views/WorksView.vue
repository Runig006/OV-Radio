<template>
    <section class="works-view">
        <div v-if="error !== null" class="notice">
            <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
            <span>{{ getApiErrorText(error) }}</span>
            <button type="button" class="btn btn-primary" @click="load">{{ t('app.retry') }}</button>
        </div>
        <p v-else-if="workers === null" class="message">{{ t('radio.works.loading') }}</p>
        <AppSheet
            v-for="worker in workers"
            :key="worker.name"
            :title="t('radio.works.workers.' + worker.name)"
            icon="list"
            :note="t('radio.works.slots', { running: worker.running.length, parallel: worker.parallel_works })"
        >
            <div class="body">
                <h3 class="group">{{ t('radio.works.running') }}</h3>
                <p v-if="worker.running.length === 0" class="empty">{{ t('radio.works.idle') }}</p>
                <ul v-else class="works">
                    <li v-for="work in worker.running" :key="work.id" class="work running">
                        <span class="lcd-tag">{{ t('radio.works.types.' + work.type) }}</span>
                        <span class="what">{{ describeWork(work) }}</span>
                        <span class="when">{{ t('radio.works.since', { time: formatTime(work.started_at) }) }}</span>
                        <span v-if="work.attempts > 0" class="attempts">{{ t('radio.works.attempt', { attempt: work.attempts + 1 }) }}</span>
                    </li>
                </ul>

                <h3 class="group">{{ t('radio.works.waiting', { total: worker.waiting_total }) }}</h3>
                <p v-if="worker.waiting.length === 0" class="empty">{{ t('radio.works.nothingWaiting') }}</p>
                <ul v-else class="works">
                    <li v-for="work in worker.waiting" :key="work.id" class="work">
                        <span class="lcd-tag">{{ t('radio.works.types.' + work.type) }}</span>
                        <span class="what">{{ describeWork(work) }}</span>
                        <span class="when">{{ formatRunAt(work) }}</span>
                        <span v-if="work.attempts > 0" class="attempts">{{ t('radio.works.attempts', { attempts: work.attempts }) }}</span>
                        <FoldedText v-if="work.last_error !== null" class="error" :text="work.last_error" />
                    </li>
                </ul>
                <p v-if="worker.waiting_total > worker.waiting.length" class="more">
                    {{ t('radio.works.more', { count: worker.waiting_total - worker.waiting.length }) }}
                </p>
            </div>
        </AppSheet>
    </section>
</template>

<script setup>
import { onMounted, onUnmounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from '../components/AppSheet.vue';
import FoldedText from '../components/FoldedText.vue';
import { getWorkerStatus } from '../api/works.js';
import { getApiErrorText } from '../errorTexts.js';
import { useWsStore } from '../stores/ws.js';
import { refText } from '../utils.js';

//What the workers of the backend do: the works each one runs and the ones that wait. Read again on every "works" message
//of the WS, which comes when a work is saved, deleted, starts or ends
const WS_KIND = 'works';
//The countdown of the retries moves with a local clock; nothing is asked to the backend
const CLOCK_MS = 1000;

const { t, locale } = useI18n();
const ws = useWsStore();
//null until loaded
const workers = ref(null);
const error = ref(null);
let isLoading = false;
//A message came while a read ran: one more read when it ends
let isStale = false;
const now = ref(Date.now());
let clock = null;

async function load() {
    if (isLoading) {
        isStale = true;
        return;
    }
    isLoading = true;
    try {
        do {
            isStale = false;
            const status = await getWorkerStatus();
            workers.value = status.workers;
            error.value = null;
        } while (isStale);
    } catch (caught) {
        error.value = caught;
    } finally {
        isLoading = false;
    }
}

function onWorksChange() {
    load();
}

//The backend sends UTC without a zone
function toDate(value) {
    const zoned = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z';
    return new Date(zoned);
}

function formatTime(value) {
    return toDate(value).toLocaleTimeString(locale.value);
}

function tick() {
    now.value = Date.now();
}

//What is left as "1 h 5 min", "2 min 41 s" or "41 s"
function formatLeft(milliseconds) {
    const seconds = Math.ceil(milliseconds / 1000);
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    if (hours > 0) {
        return t('radio.works.hoursMinutes', { hours: hours, minutes: minutes });
    }
    if (minutes > 0) {
        return t('radio.works.minutesSeconds', { minutes: minutes, seconds: seconds % 60 });
    }
    return t('radio.works.seconds', { seconds: seconds });
}

//A work that is due waits only for a free slot; a failed one counts down to its retry; any other later one says when
function formatRunAt(work) {
    const date = toDate(work.run_at);
    const left = date.getTime() - now.value;
    if (left <= 0) {
        return t('radio.works.due');
    }
    if (work.attempts > 0) {
        return t('radio.works.retryIn', { time: formatLeft(left) });
    }
    return t('radio.works.at', { time: date.toLocaleString(locale.value) });
}

//What the work is about: its playlist and source, or the songs it looks at
function describeWork(work) {
    const parts = [];
    if (work.playlist_name !== null) {
        parts.push(work.playlist_name);
    }
    if (work.source !== null) {
        parts.push(work.source.type + ': ' + refText(work.source.ref));
    }
    if (work.type === 'meta') {
        parts.push(t('radio.works.songs', { count: work.song_count }, work.song_count));
    }
    return parts.join(' · ');
}

onMounted(function () {
    ws.listen(WS_KIND, onWorksChange);
    clock = setInterval(tick, CLOCK_MS);
    load();
});

onUnmounted(function () {
    ws.unlisten(WS_KIND, onWorksChange);
    clearInterval(clock);
});
</script>
