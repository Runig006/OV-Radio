<template>
    <AppSheet class="radio-mode-sheet" :title="t('radios.mode')" icon="radio">
        <div class="body">
            <fieldset class="mode-choices" :disabled="isSaving">
                <label
                    v-for="mode in MODES"
                    :key="mode"
                    class="mode-choice"
                    :class="{ 'is-picked': radio.mode === mode }"
                >
                    <input
                        type="radio"
                        name="radio-mode"
                        :value="mode"
                        :checked="radio.mode === mode"
                        @change="changeMode(mode)"
                    >
                    <span class="mode-name">{{ t('radios.modes.' + mode + '.name') }}</span>
                    <span class="mode-hint">{{ t('radios.modes.' + mode + '.hint') }}</span>
                </label>
            </fieldset>

            <div v-if="radio.mode === RADIO_MODE.PARTY && radio.party_token" class="party-link">
                <label class="party-label" for="party-link">{{ t('radios.partyLink') }}</label>
                <div class="party-row">
                    <input
                        id="party-link"
                        ref="linkInput"
                        type="text"
                        readonly
                        class="dms-input"
                        :value="partyUrl"
                        @focus="selectLink"
                    >
                    <button type="button" class="btn btn-secondary" @click="copyLink">
                        <i class="fa-solid fa-copy" aria-hidden="true"></i> {{ t('radios.copy') }}
                    </button>
                    <button type="button" class="btn btn-secondary" :disabled="isSaving" @click="isRenewOpen = true">
                        <i class="fa-solid fa-rotate" aria-hidden="true"></i> {{ t('radios.newLink') }}
                    </button>
                </div>
            </div>
        </div>

        <!-- The old link stops working at once, so it is asked first -->
        <AppDialog v-model="isRenewOpen" :title="t('radios.newLinkTitle', { name: radio.name })">
            <p>{{ t('radios.newLinkText') }}</p>
            <template #actions>
                <button type="button" class="btn btn-secondary" @click="isRenewOpen = false">
                    {{ t('radios.cancel') }}
                </button>
                <button
                    type="button"
                    class="btn btn-danger"
                    :class="{ loading: isSaving }"
                    :disabled="isSaving"
                    @click="renewLink"
                >
                    {{ t('radios.newLink') }}
                </button>
            </template>
        </AppDialog>
    </AppSheet>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppDialog from './AppDialog.vue';
import AppSheet from './AppSheet.vue';
import { changeRadioMode, RADIO_MODE, renewPartyLink } from '../api/radios.js';
import { useRadiosStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';

//The mode of a radio and, in a party, its link. Only its editors reach it
const props = defineProps({
    //The radio as the store has it
    radio: { type: Object, required: true }
});

const MODES = [RADIO_MODE.PRIVATE, RADIO_MODE.PUBLIC, RADIO_MODE.PARTY];

const { t } = useI18n();
const radios = useRadiosStore();
const toasts = useToastStore();
const linkInput = ref(null);
const isSaving = ref(false);
const isRenewOpen = ref(false);

//The page of the party, in the same app, for whoever opens the link
const partyUrl = computed(function () {
    return location.origin + location.pathname + '#/party/' + props.radio.party_token;
});

//The radio comes back from the API as it is now, with its link when it is a party
async function changeMode(mode) {
    isSaving.value = true;
    try {
        radios.put(await changeRadioMode(props.radio.id, mode));
        toasts.showSuccess(t('radios.modeSaved'));
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSaving.value = false;
    }
}

async function renewLink() {
    isSaving.value = true;
    try {
        radios.put(await renewPartyLink(props.radio.id));
        isRenewOpen.value = false;
        toasts.showSuccess(t('radios.newLinkDone'));
    } catch (error) {
        toasts.showError(error);
    } finally {
        isSaving.value = false;
    }
}

function selectLink() {
    linkInput.value.select();
}

//The clipboard asks for a secure page; when it says no, the link stays selected for the user to copy
async function copyLink() {
    try {
        await navigator.clipboard.writeText(partyUrl.value);
        toasts.showSuccess(t('radios.copied'));
    } catch (error) {
        selectLink();
        toasts.showError(new Error(t('radios.copyFailed')));
    }
}
</script>
