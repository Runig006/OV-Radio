<template>
    <section class="page radios-view container-xxl">
        <PageHeader :title="t('radios.title')">
            <template #actions>
                <IconButton icon="plus" variant="primary" :label="t('radios.new')" @click="isNewOpen = true" />
            </template>
        </PageHeader>

        <StateMessage v-if="listing.total === 0" :text="t('radios.empty')" />
        <div v-else-if="listing.total !== null" class="radio-sheets">
            <RadioSheet v-for="radio in rows" :key="radio.id" :radio="radio" />
        </div>
        <ListingScroll :listing-key="key" />

        <RadioNameDialog
            v-model="isNewOpen"
            :title="t('radios.newTitle')"
            :confirm-text="t('radios.create')"
            :is-sending="isCreating"
            @confirm="createRadio"
        />
    </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import IconButton from '../components/IconButton.vue';
import ListingScroll from '../components/ListingScroll.vue';
import PageHeader from '../components/PageHeader.vue';
import RadioNameDialog from '../components/RadioNameDialog.vue';
import RadioSheet from '../components/RadioSheet.vue';
import StateMessage from '../components/StateMessage.vue';
import { useListing } from '../composables/useListing.js';
import { useRadiosStore, useSongsStore } from '../stores/library.js';
import { usePlayerStore } from '../stores/player.js';
import { useToastStore } from '../stores/toasts.js';

const { t } = useI18n();
const router = useRouter();
const radios = useRadiosStore();
const player = usePlayerStore();
const songs = useSongsStore();
const toasts = useToastStore();
const isNewOpen = ref(false);
const isCreating = ref(false);

//The one list of the radios; the backend gives the ones of the user only
const key = 'radios';
//What this page is called when it tells the player which radios it shows
const PLAYER_KEY = 'radios';

const { listing, rows } = useListing(key, 'radios', {});

//The playback of the radios shown, in one QUERY; a radio that comes in by scrolling is asked for alone. The WS says the
//rest
watch(function () {
    const ids = [];
    for (const radio of rows.value) {
        ids.push(radio.id);
    }
    return ids;
}, function (ids) {
    player.show(PLAYER_KEY, ids).catch(toasts.showError);
}, { immediate: true });

//The songs that are on, asked for with the ids, as the other pages do
const missingSongIds = computed(function () {
    const ids = [];
    for (const radio of rows.value) {
        const state = player.states[radio.id];
        if (state !== undefined && state.song_id !== null && songs.byId[state.song_id] === undefined) {
            ids.push(state.song_id);
        }
    }
    return ids;
});

watch(missingSongIds, async function (ids) {
    if (ids.length === 0) {
        return;
    }
    try {
        await songs.fetch(ids);
    } catch (error) {
        toasts.showError(error);
    }
}, { immediate: true });

onBeforeUnmount(function () {
    player.hide(PLAYER_KEY);
});

//The radio is made with the name asked and its page opens
async function createRadio(name) {
    isCreating.value = true;
    let made = null;
    try {
        const saved = await radios.save([{ name: name }]);
        made = saved[0];
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isCreating.value = false;
    }
    isNewOpen.value = false;
    router.push({ name: 'radio', params: { id: made.id } });
}
</script>
