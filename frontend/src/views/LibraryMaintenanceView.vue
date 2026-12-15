<template>
    <section class="library-maintenance-view">
        <AppSheet :title="t('app.libraryMaintenance.title')" icon="list" :intro="t('app.libraryMaintenance.intro')">
            <div class="body">
                <p v-if="error !== null" class="notice">
                    <span class="lcd-tag bad">{{ t('app.form.failed') }}</span>
                    <span>{{ getApiErrorText(error) }}</span>
                </p>
                <ul class="counts">
                    <li v-for="kind in KINDS" :key="kind">
                        <span>{{ t('app.libraryMaintenance.kinds.' + kind) }}</span>
                        <span class="count">{{ countText(kind) }}</span>
                    </li>
                </ul>
                <p v-if="result !== null" class="notice">
                    <span class="lcd-tag">{{ t('app.libraryMaintenance.done') }}</span>
                    <span>{{ t('app.libraryMaintenance.deleted', countParams(result)) }}</span>
                </p>
            </div>
            <template #foot>
                <button
                    type="button"
                    class="btn btn-secondary"
                    :disabled="isLoading || isCleaning"
                    @click="load"
                >
                    {{ t('app.libraryMaintenance.count') }}
                </button>
                <button
                    type="button"
                    class="btn btn-danger"
                    :disabled="!canClean"
                    @click="confirming = true"
                >
                    {{ t('app.libraryMaintenance.clean') }}
                </button>
            </template>
        </AppSheet>

        <AppDialog
            v-model="confirming"
            :title="t('app.libraryMaintenance.confirmTitle')"
            class="library-maintenance-dialog"
        >
            <p>{{ t('app.libraryMaintenance.confirm', countParams(counts)) }}</p>
            <div class="confirm-actions">
                <button type="button" class="btn btn-secondary" :disabled="isCleaning" @click="confirming = false">
                    {{ t('app.libraryMaintenance.cancel') }}
                </button>
                <button type="button" class="btn btn-danger" :disabled="isCleaning" @click="clean">
                    {{ t('app.libraryMaintenance.confirmButton') }}
                </button>
            </div>
        </AppDialog>
    </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from '../components/AppDialog.vue';
import AppSheet from '../components/AppSheet.vue';
import { deleteUnused, getUnused } from '../api/library.js';
import { getApiErrorText } from '../errorTexts.js';

//The kinds the cleanup counts, in the order the page shows them
const KINDS = ['albums', 'artists', 'genres'];

const { t } = useI18n();
//How many of each have no song, or null until they are counted
const counts = ref(null);
//What the last cleanup deleted, or null
const result = ref(null);
const error = ref(null);
const isLoading = ref(false);
const isCleaning = ref(false);
const confirming = ref(false);

//Only with something to delete, and not while the API is being asked
const canClean = computed(function () {
    if (counts.value === null || isLoading.value || isCleaning.value) {
        return false;
    }
    return counts.value.albums + counts.value.artists + counts.value.genres > 0;
});

onMounted(load);

//Counts what has no song; the button asks again
async function load() {
    isLoading.value = true;
    error.value = null;
    try {
        counts.value = await getUnused();
    } catch (requestError) {
        error.value = requestError;
    } finally {
        isLoading.value = false;
    }
}

//Deletes what has no song, shows what went, and counts again
async function clean() {
    isCleaning.value = true;
    error.value = null;
    result.value = null;
    try {
        result.value = await deleteUnused();
    } catch (requestError) {
        error.value = requestError;
        return;
    } finally {
        isCleaning.value = false;
        confirming.value = false;
    }
    await load();
}

//The number of one kind, or a dash until it is counted
function countText(kind) {
    if (counts.value === null) {
        return '–';
    }
    return String(counts.value[kind]);
}

//The three numbers as the texts take them; nothing counted yet is 0
function countParams(values) {
    if (values === null) {
        return { albums: 0, artists: 0, genres: 0 };
    }
    return {
        albums: values.albums,
        artists: values.artists,
        genres: values.genres
    };
}
</script>
