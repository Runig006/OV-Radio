<template>
    <section class="works-view">
        <div v-if="hasLoadFailed" class="message">
            <button type="button" class="btn btn-primary" @click="load">{{ t('app.retry') }}</button>
        </div>
        <AppLoading v-else-if="workers === null" />
        <AppSheet
            v-for="worker in workers"
            :key="worker.name"
            :title="t('radio.works.workers.' + worker.name)"
            icon="list"
            :note="t('radio.works.slots', { running: worker.running.length, parallel: worker.parallel_works })"
        >
            <template #head>
                <button
                    type="button"
                    class="btn btn-secondary"
                    :class="{ loading: isBusy(worker.name) }"
                    :disabled="isBusy(worker.name)"
                    @click="togglePause(worker)"
                >
                    <i :class="worker.is_paused ? 'fa-solid fa-play' : 'fa-solid fa-pause'"></i>
                    {{ worker.is_paused ? t('radio.works.resume') : t('radio.works.pause') }}
                </button>
            </template>
            <div class="body">
                <div v-for="block in worker.blocks" :key="blockKey(block)" class="module-block">
                    <p class="text">{{ describeBlock(block) }}</p>
                    <button
                        type="button"
                        class="btn btn-secondary"
                        :class="{ loading: isBusy(blockKey(block)) }"
                        :disabled="isBusy(blockKey(block))"
                        @click="retryNow(block)"
                    >
                        {{ t('radio.works.retryNow') }}
                    </button>
                    <FoldedText class="error" :text="block.error" />
                </div>
                <span v-if="worker.is_paused" class="lcd-tag">{{ t('radio.works.paused') }}</span>
                <h3 class="group">{{ t('radio.works.running') }}</h3>
                <p v-if="worker.running.length === 0" class="empty">{{ t('radio.works.idle') }}</p>
                <ul v-else class="works">
                    <li v-for="work in worker.running" :key="work.id" class="work running">
                        <span class="lcd-tag">{{ t('radio.works.types.' + work.type) }}</span>
                        <span class="what">{{ describeWork(work) }}</span>
                        <span class="when">{{ t('radio.works.since', { time: formatTime(work.started_at) }) }}</span>
                        <span v-if="work.attempts > 0" class="attempts">{{ t('radio.works.attempt', { attempt: work.attempts + 1 }) }}</span>
                        <span v-if="work.last_line !== null" class="log-line" :class="work.last_line.level">
                            {{ work.last_line.text }}
                        </span>
                    </li>
                </ul>

                <template v-for="group in listGroups(worker)" :key="group.name">
                    <h3 class="group">{{ t('radio.works.' + group.name, { total: group.total }) }}</h3>
                    <p v-if="group.works.length === 0" class="empty">{{ t('radio.works.' + group.empty) }}</p>
                    <ul v-else class="works">
                        <li v-for="work in group.works" :key="work.id" class="work">
                            <span class="lcd-tag">{{ t('radio.works.types.' + work.type) }}</span>
                            <span class="what">{{ describeWork(work) }}</span>
                            <span v-if="work.run_at !== null" class="when">
                                {{ formatRunAt(work, worker.is_paused) }}
                            </span>
                            <span v-if="work.attempts > 0" class="attempts">
                                {{ t('radio.works.attempts', { attempts: work.attempts }) }}
                            </span>
                            <span v-if="isWaitingForBlock(work, worker)" class="waiting-block">
                                {{ t('radio.works.waitingBlock') }}
                            </span>
                            <FoldedText
                                v-else-if="work.last_error !== null"
                                class="error"
                                :text="work.last_error"
                            />
                        </li>
                    </ul>
                    <p v-if="group.total > group.works.length" class="more">
                        {{ t('radio.works.more', { count: group.total - group.works.length }) }}
                    </p>
                </template>
            </div>
        </AppSheet>
    </section>
</template>

<script setup>
import { onMounted, onUnmounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppLoading from '../components/AppLoading.vue';
import AppSheet from '../components/AppSheet.vue';
import FoldedText from '../components/FoldedText.vue';
import { getWorkerStatus, pauseWorker, unblockModule } from '../api/works.js';
import { moduleLabel } from '../i18n.js';
import { useToastStore } from '../stores/toasts.js';
import { useWsStore } from '../stores/ws.js';
import { refText } from '../utils.js';

//What the workers of the backend do: the works each one runs and the ones that wait. Read again on every "works" message
//of the WS, which comes when a work is saved, deleted, starts or ends
const WS_KIND = 'works';
//The countdown of the retries moves with a local clock; nothing is asked to the backend
const CLOCK_MS = 1000;
//A work whose module is switched off waits with its run_at in this year (PARKED_RUN_AT of the backend)
const PARKED_YEAR = 9999;

const { t, locale } = useI18n();
const ws = useWsStore();
const toasts = useToastStore();
//null until loaded
const workers = ref(null);
//The last read failed: the retry key shows, the toast said what failed
const hasLoadFailed = ref(false);
//The names of the workers whose pause or resume request runs
const busyNames = ref([]);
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
            hasLoadFailed.value = false;
        } while (isStale);
    } catch (caught) {
        hasLoadFailed.value = true;
        toasts.showError(caught);
    } finally {
        isLoading = false;
    }
}

function onWorksChange() {
    load();
}

function isBusy(name) {
    return busyNames.value.includes(name);
}

//Pauses a running worker or resumes a paused one; the works list is read again after the answer
async function togglePause(worker) {
    busyNames.value = [...busyNames.value, worker.name];
    try {
        await pauseWorker(worker.name, !worker.is_paused);
        await load();
    } catch (caught) {
        toasts.showError(caught);
    } finally {
        busyNames.value = busyNames.value.filter(function (name) {
            return name !== worker.name;
        });
    }
}

//A module has a block for each account it uses, and one for its calls without account (account_id null)
function blockKey(block) {
    return 'block:' + block.module + ':' + block.account_id;
}

//Takes away the block of a module: its next download tests it at once, and the works that wait for it are due now
async function retryNow(block) {
    busyNames.value = [...busyNames.value, blockKey(block)];
    try {
        await unblockModule(block.module, block.account_id);
        await load();
    } catch (caught) {
        toasts.showError(caught);
    } finally {
        busyNames.value = busyNames.value.filter(function (name) {
            return name !== blockKey(block);
        });
    }
}

//Whose account is blocked: the one of the server, the one of a user, or no account
function describeOwner(block) {
    if (block.account_id === null) {
        return t('radio.works.accountNone');
    }
    if (block.account_owner === null) {
        return t('radio.works.accountServer');
    }
    return t('radio.works.accountUser', { name: block.account_owner });
}

//What a module refuses, for which account, and until when; a block whose time has passed waits for a download to test it
function describeBlock(block) {
    const label = moduleLabel(block.module) + ' (' + describeOwner(block) + ')';
    if (block.is_probing) {
        return t('radio.works.blockProbing', { module: label });
    }
    const left = toDate(block.blocked_until).getTime() - now.value;
    if (left <= 0) {
        return t('radio.works.blockExpired', { module: label });
    }
    return t('radio.works.blocked', { module: label, time: formatLeft(left) });
}

//A work that waits for the block of its module did not fail
function isWaitingForBlock(work, worker) {
    for (const block of worker.blocks) {
        if (block.waiting_work_ids.includes(work.id)) {
            return true;
        }
    }
    return false;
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

//The works that wait, in three groups: the queued ones are due and wait for a slot, the scheduled ones run later
//and the waiting ones are parents that wait for their children, with no run_at
function listGroups(worker) {
    const queued = {
        name: 'queued',
        empty: 'nothingQueued',
        works: worker.queued,
        total: worker.queued_total
    };
    const scheduled = {
        name: 'scheduled',
        empty: 'nothingScheduled',
        works: worker.scheduled,
        total: worker.scheduled_total
    };
    const waiting = {
        name: 'waiting',
        empty: 'nothingWaiting',
        works: worker.waiting,
        total: worker.waiting_total
    };
    return [queued, scheduled, waiting];
}

//A work that is due waits only for a free slot, or for the resume of a paused worker; a failed one counts down to its
//retry; any other later one says when
function formatRunAt(work, isPaused) {
    const date = toDate(work.run_at);
    if (date.getUTCFullYear() >= PARKED_YEAR) {
        return t('radio.works.parked');
    }
    const left = date.getTime() - now.value;
    if (left <= 0) {
        if (isPaused) {
            return t('radio.works.waitingPaused');
        }
        return t('radio.works.due');
    }
    if (work.attempts > 0) {
        return t('radio.works.retryIn', { time: formatLeft(left) });
    }
    return t('radio.works.at', { time: date.toLocaleString(locale.value) });
}

//What the work is about: its playlist or radio and source, or the songs it looks at and the modules that run on them
function describeWork(work) {
    const parts = [];
    if (work.playlist_name !== null) {
        parts.push(work.playlist_name);
    }
    if (work.radio_name !== null) {
        parts.push(work.radio_name);
    }
    if (work.source !== null) {
        parts.push(work.source.type + ': ' + refText(work.source.ref));
    }
    if (work.type === 'meta') {
        if (work.modules.length > 0) {
            const labels = [];
            for (const name of work.modules) {
                labels.push(moduleLabel(name));
            }
            parts.push(labels.join(', '));
        }
    }
    //An import of songs counts them; an import of a source names its source above
    if (work.type === 'meta' || work.type === 'song_download' || (work.type === 'import' && work.source === null)) {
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
