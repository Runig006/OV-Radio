<template>
    <AppDialog :model-value="modelValue" :title="t('radios.discoverTitle', { name: radio.name })" @update:model-value="setOpen">
        <div class="radio-discover">
            <!-- The number of songs: the manual discover queues it now, and it is also how many the automatic one adds -->
            <div class="discover-field">
                <span class="discover-label">{{ t('radios.discoverCount') }}</span>
                <NumberInput
                    v-model="count"
                    stepper
                    name="discover_count"
                    :min="MIN_COUNT"
                    :max="MAX_COUNT"
                    :aria-label="t('radios.discoverCount')"
                    :custom-validation-texts="{ fieldLabel: 'radios.discoverCount' }"
                />
            </div>
            <div class="discover-row">
                <button
                    type="button"
                    class="btn btn-secondary"
                    :class="{ loading: isQueuing }"
                    :disabled="radio.is_discovering || isQueuing || !isCountValid"
                    @click="discoverNow"
                >
                    <template v-if="radio.is_discovering">
                        <i class="fa-solid fa-spinner fa-spin"></i> {{ t('radios.discovering') }}
                    </template>
                    <template v-else>
                        <i class="fa-solid fa-wand-magic-sparkles"></i> {{ t('radios.discoverNow') }}
                    </template>
                </button>
            </div>

            <!-- The automatic one: on or off, when it runs, and whose accounts it uses -->
            <div class="discover-auto">
                <CheckBoxInput v-model="isAuto" name="auto_discover" label="radios.auto" switch inline justify />
            </div>
            <div class="discover-field">
                <span class="discover-label">{{ t('radios.autoBelow') }}</span>
                <NumberInput
                    v-model="below"
                    stepper
                    name="auto_discover_below"
                    :min="MIN_BELOW"
                    :max="MAX_BELOW"
                    :aria-label="t('radios.autoBelow')"
                    :custom-validation-texts="{ fieldLabel: 'radios.autoBelow' }"
                />
            </div>
            <div>
                <CheckBoxInput
                    :model-value="isMine"
                    name="auto_discover_account"
                    label="radios.useMyAccount"
                    switch
                    inline
                    justify
                    @update:model-value="setMine"
                />
                <p class="discover-account">{{ accountLine }}</p>
            </div>
        </div>
        <template #actions>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('radios.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSaving }"
                :disabled="isSaving || !isChanged || !isCountValid || !isBelowValid"
                @click="saveAuto"
            >
                {{ t('radios.save') }}
            </button>
        </template>
    </AppDialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import CheckBoxInput from '@doubledot/dmsc/components/form/inputs/checkBoxInput.vue';
import NumberInput from '@doubledot/dmsc/components/form/inputs/numberInput.vue';
import AppDialog from './AppDialog.vue';
import { discoverRadio, saveAutoDiscover } from '../api/radios.js';
import { useAuthStore } from '../stores/auth.js';
import { useRadiosStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';

//The limits the backend has for the songs of a discover and for the songs ahead that start the automatic one
const MIN_COUNT = 1;
const MAX_COUNT = 50;
const MIN_BELOW = 1;
const MAX_BELOW = 20;

//Everything about discovering songs in a radio: the manual discover now, and the automatic one with its own numbers and the
//account it uses. Only an editor with library.add opens it. The WS keeps the radio up to date, so nothing is polled
const props = defineProps({
    //Whether it is open: v-model
    modelValue: {
        type: Boolean,
        default: false
    },
    radio: {
        type: Object,
        required: true
    }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const auth = useAuthStore();
const radios = useRadiosStore();
const toasts = useToastStore();
const count = ref(props.radio.auto_discover_count);
const below = ref(props.radio.auto_discover_below);
const isAuto = ref(props.radio.auto_discover);
//The account switch: it starts on when the automatic one uses the account of any user. Until the user presses it the account
//is kept as it is; after, on sends the account of this user and off the ones of the server
const isMine = ref(props.radio.auto_discover_user_id !== null);
const isAccountTouched = ref(false);
const isQueuing = ref(false);
const isSaving = ref(false);

//Each time the dialog opens it starts from the radio as it is
watch(function () {
    return props.modelValue;
}, function (isOpen) {
    if (isOpen) {
        fillFromRadio();
    }
});

function fillFromRadio() {
    count.value = props.radio.auto_discover_count;
    below.value = props.radio.auto_discover_below;
    isAuto.value = props.radio.auto_discover;
    isMine.value = props.radio.auto_discover_user_id !== null;
    isAccountTouched.value = false;
}

//A field is a text while it is typed: a whole number inside the limits, or nothing
function readWhole(value, min, max) {
    if (value === '' || value === null || value === undefined) {
        return null;
    }
    const number = Number(value);
    if (!Number.isInteger(number) || number < min || number > max) {
        return null;
    }
    return number;
}

const isCountValid = computed(function () {
    return readWhole(count.value, MIN_COUNT, MAX_COUNT) !== null;
});

const isBelowValid = computed(function () {
    return readWhole(below.value, MIN_BELOW, MAX_BELOW) !== null;
});

//What the save sends for the account: the ones it had, this user's, or the server's
const account = computed(function () {
    if (!isAccountTouched.value) {
        return 'keep';
    }
    return isMine.value ? 'mine' : 'none';
});

//Whose accounts the automatic one would use after the save
const accountLine = computed(function () {
    if (isAccountTouched.value) {
        if (isMine.value) {
            return t('radios.accountOf', { name: auth.user.name });
        }
        return t('radios.accountServer');
    }
    if (props.radio.auto_discover_user_id === null) {
        return t('radios.accountServer');
    }
    return t('radios.accountOf', { name: props.radio.auto_discover_user_name });
});

const isChanged = computed(function () {
    return isAuto.value !== props.radio.auto_discover
        || readWhole(below.value, MIN_BELOW, MAX_BELOW) !== props.radio.auto_discover_below
        || readWhole(count.value, MIN_COUNT, MAX_COUNT) !== props.radio.auto_discover_count
        || account.value !== 'keep';
});

function setOpen(value) {
    emit('update:modelValue', value);
}

function setMine(value) {
    isMine.value = value;
    isAccountTouched.value = true;
}

//The manual discover is queued; the 422 texts of the backend go to a toast as they come, queued false says one is going already
async function discoverNow() {
    if (isQueuing.value || props.radio.is_discovering || !isCountValid.value) {
        return;
    }
    isQueuing.value = true;
    try {
        const answer = await discoverRadio(props.radio.id, readWhole(count.value, MIN_COUNT, MAX_COUNT));
        const key = answer.queued ? 'radios.discoverQueued' : 'radios.discoverRunning';
        toasts.showSuccess(t(key));
    } catch (requestError) {
        toasts.showError(requestError);
    } finally {
        isQueuing.value = false;
    }
}

//The automatic discover is saved with the numbers as they are, and the radio the answer brings replaces the one in the store
async function saveAuto() {
    if (isSaving.value || !isChanged.value || !isCountValid.value || !isBelowValid.value) {
        return;
    }
    isSaving.value = true;
    try {
        const saved = await saveAutoDiscover(
            props.radio.id,
            isAuto.value,
            readWhole(below.value, MIN_BELOW, MAX_BELOW),
            readWhole(count.value, MIN_COUNT, MAX_COUNT),
            account.value
        );
        radios.put(saved);
        toasts.showSuccess(t('radios.autoSaved'));
        setOpen(false);
    } catch (requestError) {
        toasts.showError(requestError);
    } finally {
        isSaving.value = false;
    }
}
</script>
