<template>
    <section class="jobs-view">
        <AppSheet :title="t('app.jobs.title')" icon="disc">
            <div class="body">
                <p v-if="error !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ getApiErrorText(error) }}</span>
                </p>
                <ul v-else-if="workers.isLoaded" class="spines">
                    <li
                        v-for="(worker, index) in pipeline"
                        :key="worker.name"
                        class="spine"
                        :class="'ov-shell-' + (index % 8)"
                    >
                        <span class="lcd-tag" :class="{ dim: worker.handling.length === 0, bad: worker.paused }">
                            {{ getTagText(worker) }}
                        </span>
                        <span class="label">
                            <span class="title">{{ t('app.jobs.stages.' + worker.name) }}</span>
                            <span class="sub">{{ getCountsText(worker) }}</span>
                            <span v-if="getHandlingText(worker) !== ''" class="sub">{{ getHandlingText(worker) }}</span>
                        </span>
                        <button
                            v-if="worker.failed > 0"
                            type="button"
                            class="btn btn-primary"
                            :disabled="retrying !== null"
                            @click="retry(worker)"
                        >
                            <i class="fa-solid fa-rotate" aria-hidden="true"></i> {{ t('app.jobs.retryAll') }}
                        </button>
                        <button
                            type="button"
                            class="btn btn-secondary"
                            :disabled="pausing !== null"
                            @click="togglePause(worker)"
                        >
                            <i class="fa-solid" :class="worker.paused ? 'fa-play' : 'fa-pause'" aria-hidden="true"></i>
                            {{ worker.paused ? t('app.jobs.resume') : t('app.jobs.pause') }}
                        </button>
                    </li>
                </ul>
                <p v-if="retryError !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ getApiErrorText(retryError) }}</span>
                </p>
                <p v-if="pauseError !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ getApiErrorText(pauseError) }}</span>
                </p>
            </div>
        </AppSheet>
    </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from '../components/AppSheet.vue';
import { SONG_STATUS } from '../songStatus.js';
import { useSongsStore } from '../stores/entities.js';
import { usePlaylistsStore } from '../stores/playlists.js';
import { useWorkersStore } from '../stores/workers.js';
import { getApiErrorText } from '../errorTexts.js';

//The failed status each stage leaves, for its retry button
const FAILED_STATUSES = {
    downloads: SONG_STATUS.FAILED,
    tags: SONG_STATUS.TAG_FAILED
};
//Stages whose ids are songs: their titles come from the songs store
const SONG_STAGES = ['downloads', 'tags', 'place'];

const { t } = useI18n();
const workers = useWorkersStore();
const songs = useSongsStore();
const playlists = usePlaylistsStore();
const error = ref(null);
const retrying = ref(null);
const retryError = ref(null);
const pausing = ref(null);
const pauseError = ref(null);

//The workers in the order of the pipeline
const pipeline = computed(function () {
    const list = [];
    for (const name of workers.names) {
        list.push(workers.workersByName[name]);
    }
    return list;
});

//The song ids the song stages are handling now, so their rows are in the store
const handledSongIds = computed(function () {
    const ids = [];
    for (const worker of pipeline.value) {
        if (SONG_STAGES.includes(worker.name)) {
            for (const id of worker.handling) {
                ids.push(id);
            }
        }
    }
    return ids;
});

watch(handledSongIds, function (ids) {
    if (ids.length > 0) {
        songs.ensure(ids).catch(function () {});
    }
}, { immediate: true });

onMounted(load);

async function load() {
    error.value = null;
    if (playlists.playlistIds === null) {
        playlists.loadPlaylists().catch(function () {});
    }
    try {
        await workers.loadWorkers();
    } catch (loadError) {
        error.value = loadError;
    }
}

function getCountsText(worker) {
    const parts = [t('app.jobs.handling', { count: worker.handling.length }), t('app.jobs.queued', { count: worker.queued })];
    if (worker.failed !== null) {
        parts.push(t('app.jobs.failed', { count: worker.failed }));
    }
    return parts.join(' · ');
}

//What it is on now: song titles, playlist names; additions only count
function getHandlingText(worker) {
    const names = [];
    for (const id of worker.handling) {
        if (SONG_STAGES.includes(worker.name) && songs.byId[id] !== undefined) {
            names.push(songs.byId[id].title);
        }
        if (worker.name === 'sync' && playlists.playlistsById[id] !== undefined) {
            names.push(playlists.playlistsById[id].name);
        }
    }
    return names.join(', ');
}

//Paused wins: a paused worker may still be ending its last batch
function getTagText(worker) {
    if (worker.paused) {
        return t('app.jobs.paused');
    }
    return worker.handling.length > 0 ? t('app.jobs.working') : t('app.jobs.idle');
}

async function togglePause(worker) {
    pausing.value = worker.name;
    pauseError.value = null;
    try {
        await workers.setPaused(worker.name, !worker.paused);
    } catch (requestError) {
        pauseError.value = requestError;
    } finally {
        pausing.value = null;
    }
}

//The counts come back by worker.updated
async function retry(worker) {
    retrying.value = worker.name;
    retryError.value = null;
    try {
        await workers.retryFailed(FAILED_STATUSES[worker.name]);
    } catch (requestError) {
        retryError.value = requestError;
    } finally {
        retrying.value = null;
    }
}
</script>
