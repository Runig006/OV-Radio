<template>
    <AppDialog
        class="radio-discover-dialog"
        :model-value="modelValue"
        :title="t('radios.discoverTitle', { name: radio.name })"
        @update:model-value="setOpen"
    >
        <div class="radio-discover">
            <!-- One number for both: how many songs a discover looks for, by hand or by itself -->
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

            <!-- The only module that suggests the songs, for both too; the one of the radio is there also while it is off -->
            <div>
                <div class="discover-field">
                    <span class="discover-label">{{ t('radios.discoverModule') }}</span>
                    <div class="discover-module">
                        <SelectInput
                            v-model="module"
                            name="discover_module"
                            value-by="name"
                            text-by="label"
                            :options="moduleOptions"
                            :aria-label="t('radios.discoverModule')"
                            :custom-validation-texts="{ fieldLabel: 'radios.discoverModule' }"
                        />
                    </div>
                </div>
                <p v-if="isModuleOff" class="discover-off">{{ t('radios.moduleOff', { name: moduleLabel(module) }) }}</p>
            </div>

            <!-- The same discover by itself: when it runs and whose accounts it uses, only while it is on -->
            <CheckBoxInput
                :model-value="isAuto"
                name="auto_discover"
                label="radios.auto"
                switch
                inline
                justify
                @update:model-value="setAuto"
            />
            <div v-if="isAuto" class="discover-auto">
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
                <div v-if="hasUserAccounts">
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
        </div>
        <template #actions>
            <button
                type="button"
                class="btn btn-secondary discover-now"
                :class="{ loading: isQueuing }"
                :disabled="radio.is_discovering || isQueuing || !isCountValid || !isModuleOn"
                @click="discoverNow"
            >
                <template v-if="radio.is_discovering">
                    <span class="ov-ring" aria-hidden="true"></span> {{ t('radios.discovering') }}
                </template>
                <template v-else>
                    <i class="fa-solid fa-wand-magic-sparkles"></i> {{ t('radios.discoverNow') }}
                </template>
            </button>
            <button type="button" class="btn btn-secondary" @click="setOpen(false)">
                {{ t('radios.cancel') }}
            </button>
            <button
                type="button"
                class="btn btn-primary"
                :class="{ loading: isSaving }"
                :disabled="isSaving || !isChanged || !isCountValid || !isBelowValid || module === null"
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
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import AppDialog from './AppDialog.vue';
import { discoverRadio, getDiscoverModules, saveAutoDiscover } from '../api/radios.js';
import { moduleLabel } from '../i18n.js';
import { useAuthStore } from '../stores/auth.js';
import { useRadiosStore } from '../stores/library.js';
import { useToastStore } from '../stores/toasts.js';

//The limits the backend has for the songs of a discover and for the songs ahead that start the automatic one
const MIN_COUNT = 1;
const MAX_COUNT = 50;
const MIN_BELOW = 1;
const MAX_BELOW = 20;

//Discovering songs in a radio: one number of songs and one module that suggests them, used by the discover now and by the
//automatic one, which adds when it runs and the account it uses. Only an editor with library.add opens it. The WS keeps the radio up to date, so nothing is polled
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
const module = ref(props.radio.auto_discover_module);
//The modules that are on, read each time the dialog opens; null until they come
const modules = ref(null);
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
        loadModules();
    }
});

function fillFromRadio() {
    count.value = props.radio.auto_discover_count;
    below.value = props.radio.auto_discover_below;
    isAuto.value = props.radio.auto_discover;
    module.value = props.radio.auto_discover_module;
    isMine.value = props.radio.auto_discover_user_id !== null;
    isAccountTouched.value = false;
}

async function loadModules() {
    try {
        modules.value = await getDiscoverModules();
    } catch (requestError) {
        toasts.showError(requestError);
    }
}

//The module that is picked, as the list gives it; undefined while it is off or the list has not come
const pickedModule = computed(function () {
    return (modules.value ?? []).find(function (entry) {
        return entry.name === module.value;
    });
});

const isModuleOn = computed(function () {
    return pickedModule.value !== undefined;
});

const isModuleOff = computed(function () {
    return modules.value !== null && module.value !== null && !isModuleOn.value;
});

const hasUserAccounts = computed(function () {
    return isModuleOn.value && pickedModule.value.has_user_accounts;
});

//The modules that are on, and the one of the radio when it is not one of them
const moduleOptions = computed(function () {
    const names = [];
    for (const entry of modules.value ?? []) {
        names.push(entry.name);
    }
    const own = props.radio.auto_discover_module;
    if (own !== null && !names.includes(own)) {
        names.push(own);
    }
    return names.map(function (name) {
        return { name: name, label: moduleLabel(name) };
    });
});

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
        || module.value !== props.radio.auto_discover_module
        || readWhole(below.value, MIN_BELOW, MAX_BELOW) !== props.radio.auto_discover_below
        || readWhole(count.value, MIN_COUNT, MAX_COUNT) !== props.radio.auto_discover_count
        || account.value !== 'keep';
});

function setOpen(value) {
    emit('update:modelValue', value);
}

//Switched off its fields are hidden: a wrong number there goes back to the one of the radio, so it does not block the save
function setAuto(value) {
    isAuto.value = value;
    if (!value && !isBelowValid.value) {
        below.value = props.radio.auto_discover_below;
    }
}

function setMine(value) {
    isMine.value = value;
    isAccountTouched.value = true;
}

//The manual discover is queued; the 422 texts of the backend go to a toast as they come, queued false says one is going already
async function discoverNow() {
    if (isQueuing.value || props.radio.is_discovering || !isCountValid.value || !isModuleOn.value) {
        return;
    }
    isQueuing.value = true;
    try {
        const answer = await discoverRadio(props.radio.id, readWhole(count.value, MIN_COUNT, MAX_COUNT), module.value);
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
    if (isSaving.value || !isChanged.value || !isCountValid.value || !isBelowValid.value || module.value === null) {
        return;
    }
    isSaving.value = true;
    try {
        const saved = await saveAutoDiscover(
            props.radio.id,
            isAuto.value,
            readWhole(below.value, MIN_BELOW, MAX_BELOW),
            readWhole(count.value, MIN_COUNT, MAX_COUNT),
            module.value,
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
