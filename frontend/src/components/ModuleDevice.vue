<template>
    <li class="module-device">
        <details>
            <summary class="spine" :class="shellClass">
                <span class="label">
                    <span class="title">{{ shownName }}</span>
                    <span class="sub">{{ connectionText }}</span>
                </span>
                <span class="lcd-tag dim arrow" aria-hidden="true">
                    <i class="fa-solid fa-chevron-down"></i>
                </span>
            </summary>
            <Form class="module-device-form" @submit="save">
                <FieldRow
                    label="radio.settings.devices.label"
                    hint="radio.settings.devices.labelHint"
                    :name="labelName"
                    wide
                >
                    <GeneralInput
                        v-model="labelText"
                        :name="labelName"
                        :placeholder="device.name"
                        :aria-label="t('radio.settings.devices.label')"
                        :custom-validation-texts="{ fieldLabel: 'radio.settings.devices.label' }"
                        rules="max:255"
                    />
                </FieldRow>
                <ModuleSettingsForm
                    v-if="deviceFields.length > 0"
                    :definitions="deviceFields"
                    :model-value="options"
                    :module-name="device.module"
                    group="devices"
                    :name-prefix="fieldPrefix"
                    @update:model-value="options = $event"
                />
                <SaveBar
                    :text="barText"
                    :is-lit="isChanged"
                    :is-saving="isSaving"
                    :save-text="t('radio.settings.save')"
                />
            </Form>
            <div class="module-device-remove">
                <IconButton
                    icon="trash"
                    variant="danger"
                    :label="t('radio.settings.devices.remove')"
                    :disabled="isSaving"
                    @click="emit('remove')"
                />
            </div>
        </details>
    </li>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { Form } from 'vee-validate';
import GeneralInput from '@doubledot/dmsc/components/form/inputs/generalInput.vue';
import FieldRow from './form/FieldRow.vue';
import IconButton from './IconButton.vue';
import ModuleSettingsForm from './ModuleSettingsForm.vue';
import SaveBar from './SaveBar.vue';
import { saveDeviceSettings } from '../api/devices.js';
import { useBusyRequest } from '../composables/useBusyRequest.js';
import { buildSpeakerSubText, getShellClass, getSpeakerName } from '../songDisplay.js';
import { useToastStore } from '../stores/toasts.js';

//A saved speaker of a module as an accordion: its spine is the head, with its shown name and whether it is connected;
//open, it has its label, the options its module declares and the key that saves everything in one request. Removing it
//is asked to the parent, which has the dialog
const props = defineProps({
    //A DeviceResource of the API
    device: {
        type: Object,
        required: true
    },
    //What the module declares for its speakers: device_fields of QUERY /modules/list, none for a module with no options
    deviceFields: {
        type: Array,
        required: true
    },
    //Reads the speakers again once this one is saved
    refresh: {
        type: Function,
        required: true
    }
});
const emit = defineEmits(['remove']);

const { t } = useI18n();
const toasts = useToastStore();
const { isBusy: isSaving, run: runSave } = useBusyRequest();

//What the speaker has saved, as the form shows it: the label text and a value for every option the module declares,
//the default of the field where nothing is saved
const saved = computed(function () {
    const values = {};
    for (const field of props.deviceFields) {
        values[field.key] = props.device.options[field.key] ?? field.default;
    }
    return {
        label: props.device.label ?? '',
        options: values
    };
});

//What is being edited: the text of the label and the whole object of the options
const labelText = ref(saved.value.label);
const options = ref({ ...saved.value.options });

const shellClass = computed(function () {
    return getShellClass(props.device.id);
});

const shownName = computed(function () {
    return getSpeakerName(props.device);
});

const connectionText = computed(function () {
    if (props.device.is_connected) {
        return buildSpeakerSubText(props.device, t('radio.settings.devices.connected'));
    }
    return buildSpeakerSubText(props.device, t('radio.settings.devices.disconnected'));
});

//Two open speakers do not share the names of their fields
const fieldPrefix = computed(function () {
    return 'device' + props.device.id + '_';
});

const labelName = computed(function () {
    return fieldPrefix.value + 'label';
});

//A label with only blanks is none
const labelValue = computed(function () {
    return labelText.value.trim();
});

const isChanged = computed(function () {
    if (labelValue.value !== saved.value.label) {
        return true;
    }
    for (const field of props.deviceFields) {
        if (options.value[field.key] !== saved.value.options[field.key]) {
            return true;
        }
    }
    return false;
});

const barText = computed(function () {
    return isChanged.value ? t('app.form.changed') : t('app.form.unchanged');
});

//The speakers are read again (the WS says it): what is being typed stays, what is not takes the new values
watch(saved, function (current, previous) {
    if (labelText.value === previous.label) {
        labelText.value = current.label;
    }
    const merged = {};
    for (const field of props.deviceFields) {
        if (options.value[field.key] === previous.options[field.key]) {
            merged[field.key] = current.options[field.key];
        } else {
            merged[field.key] = options.value[field.key];
        }
    }
    options.value = merged;
});

//No label is null; a failure leaves what was typed and the toast says why
async function save() {
    labelText.value = labelValue.value;
    let label = labelValue.value;
    if (label === '') {
        label = null;
    }
    const isDone = await runSave(async function () {
        await saveDeviceSettings(props.device.id, label, options.value);
        await props.refresh();
    });
    if (isDone) {
        toasts.showSuccess(t('radio.settings.saved'));
    }
}
</script>
