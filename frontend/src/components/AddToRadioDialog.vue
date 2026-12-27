<template>
    <AppDialog
        :model-value="modelValue"
        :title="t('radios.addTitle', { count: openedCount }, openedCount)"
        class="add-to-radio-dialog"
        @update:model-value="setOpen"
    >
        <AppLoading v-if="isLoading" />
        <template v-else>
            <p v-if="listing.error === null && ownRadios.length === 0" class="message">{{ t('radios.noRadios') }}</p>
            <div v-else-if="ownRadios.length > 0" class="radio-list">
                <button
                    v-for="radio in ownRadios"
                    :key="radio.id"
                    type="button"
                    class="btn btn-secondary radio-pick"
                    :class="{ 'is-picked': radio.id === pickedId }"
                    :aria-pressed="radio.id === pickedId ? 'true' : 'false'"
                    :disabled="isSending"
                    @click="pick(radio)"
                >
                    <span class="name">{{ radio.name }}</span>
                    <span class="radio-count">
                        {{ t('radios.songCount', { count: radio.song_count }, radio.song_count) }}
                    </span>
                </button>
                <InfiniteScroll
                    :disabled="!listings.hasMore(OWN_RADIOS_KEY) || listing.error !== null"
                    :loading="listing.isLoading"
                    @load-more="listings.loadMore(OWN_RADIOS_KEY)"
                />
            </div>
            <!-- Or a new one: typing a name leaves the radio picked -->
            <div class="dms-input-wrapper">
                <input
                    v-model="newName"
                    type="text"
                    class="dms-input"
                    :placeholder="t('radios.newPlaceholder')"
                    :aria-label="t('radios.newName')"
                    :disabled="isSending"
                    @input="pickedId = null"
                >
            </div>
        </template>

        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('radios.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSending }"
                :disabled="isSending || (pickedId === null && newName.trim() === '')"
                @click="send"
            >
                <i class="fa-solid fa-tower-broadcast"></i> {{ t('radios.add') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import AppLoading from './AppLoading.vue';
import InfiniteScroll from './InfiniteScroll.vue';
import { addRadioSongs } from '../api/radios.js';
import { useRadiosStore } from '../stores/library.js';
import { useAuthStore } from '../stores/auth.js';
import { useListingsStore } from '../stores/listings.js';
import { useToastStore } from '../stores/toasts.js';

//The listing of the radios the user edits
const OWN_RADIOS_KEY = 'own-radios';

const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    //The ids of the songs to add
    songIds: {
        type: Array,
        default: function () {
            return [];
        }
    }
});
const emit = defineEmits(['update:modelValue', 'added']);

//The same dialog as AddToPlaylistDialog for the radios: pick one of them, or write the name of a new one. Only the radios the user
//edits are listed: the others are read only for it
const { t } = useI18n();
const auth = useAuthStore();
const radios = useRadiosStore();
const listings = useListingsStore();
const toasts = useToastStore();
const listing = computed(function () {
    return listings.of(OWN_RADIOS_KEY);
});
const isLoading = computed(function () {
    return listing.value.total === null && listing.value.error === null;
});
//The radios in the order of the listing
const ownRadios = computed(function () {
    return listings.rowsOf(OWN_RADIOS_KEY);
});
const pickedId = ref(null);
const pickedName = ref('');
const newName = ref('');
const isSending = ref(false);
//How many songs the dialog was opened with: the title keeps it after the selection clears
const openedCount = ref(0);

//The form starts again each time it opens
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        openedCount.value = props.songIds.length;
        start();
    } else {
        listings.close(OWN_RADIOS_KEY);
    }
});

//The window of a song takes its dialog with it when the song goes, maybe while it is open
onBeforeUnmount(function () {
    if (props.modelValue) {
        listings.close(OWN_RADIOS_KEY);
    }
});

function setOpen(value) {
    emit('update:modelValue', value);
}

//Clears the form and loads the radios
function start() {
    pickedId.value = null;
    pickedName.value = '';
    newName.value = '';
    listings.open(OWN_RADIOS_KEY, 'radios', {
        filters: {
            editor_id: auth.user.id
        }
    });
}

//Picking a radio leaves the name of a new one
function pick(radio) {
    pickedId.value = radio.id;
    pickedName.value = radio.name;
    newName.value = '';
}

//A new radio is made first, with the name written; its id and name are the ones the songs go to
async function makeRadio() {
    const saved = await radios.save([{ name: newName.value.trim() }]);
    return saved[0];
}

//The songs go to the end of the radio, the ones it has already are skipped; the parent hears added, the dialog closes and
//a toast says how many went
async function send() {
    let radioId = pickedId.value;
    let radioName = pickedName.value;
    isSending.value = true;
    let added = 0;
    try {
        if (radioId === null) {
            const made = await makeRadio();
            radioId = made.id;
            radioName = made.name;
            //A failed add after this is tried again on this radio, not on another new one
            pickedId.value = made.id;
            pickedName.value = made.name;
            newName.value = '';
        }
        const answer = await addRadioSongs(radioId, props.songIds);
        added = answer.added;
    } catch (error) {
        toasts.showError(error);
        return;
    } finally {
        isSending.value = false;
    }
    const skipped = props.songIds.length - added;
    let text = t('radios.added', { added: added, name: radioName }, added);
    if (skipped > 0) {
        text += ' ' + t('radios.skipped', { n: skipped }, skipped);
    }
    emit('added', added);
    toasts.showSuccess(text);
    setOpen(false);
}
</script>
