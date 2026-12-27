<template>
    <FieldRow :label="label" :hint="hint" :name="isEditing ? name : null" :wide="isEditing">
        <div v-if="!isEditing" class="secret-input saved">
            <span class="state">{{ t('radio.settings.secretSet') }}</span>
            <button type="button" class="btn btn-secondary" @click="startEditing">
                {{ t('radio.settings.secretOverwrite') }}
            </button>
        </div>
        <div v-else class="secret-input">
            <TextareaInput v-if="multiline" v-model="valueProxy" :name="name" :aria-label="t(label)" :rows="8" mono />
            <PasswordInput v-else v-model="valueProxy" :name="name" :aria-label="t(label)" />
            <button v-if="isSet" type="button" class="btn btn-link" @click="cancelEditing">
                {{ t('radio.settings.secretKeep') }}
            </button>
        </div>
    </FieldRow>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import FieldRow from './FieldRow.vue';
import TextareaInput from '@doubledot/dmsc/components/form/inputs/textareaInput.vue';
import PasswordInput from '@doubledot/dmsc/components/form/inputs/passwordInput.vue';

//A secret setting: the backend never sends its value, only whether it has one. A saved one shows as saved with a key to
//overwrite it; while nobody types, the value is null and the saved one stays
defineOptions({ inheritAttrs: false });

const emit = defineEmits(['update:modelValue']);
const props = defineProps({
    modelValue: { default: null },
    name: { type: String, required: true },
    //The i18n keys of the label and of its hint
    label: { type: String, required: true },
    hint: { type: String, default: null },
    //The table has a value for it
    isSet: { type: Boolean, default: false },
    //A pasted file (cookies.txt and the like) instead of a single line
    multiline: { type: Boolean, default: false },
    //When the row was last saved; a new one starts the field over
    savedAt: { type: String, default: null },
});

const { t } = useI18n();

const isEditing = ref(!props.isSet);

const valueProxy = computed({
    get: function () {
        return props.modelValue ?? '';
    },
    set: function (value) {
        emit('update:modelValue', value);
    },
});

function startEditing() {
    isEditing.value = true;
}

//Back to the saved value: nothing is sent
function cancelEditing() {
    emit('update:modelValue', null);
    isEditing.value = false;
}

watch(
    function () {
        return [props.isSet, props.savedAt];
    },
    function () {
        isEditing.value = !props.isSet;
    }
);
</script>
