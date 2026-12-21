<template>
    <!-- Folded: the ids are seldom touched; the head says how many there are -->
    <details class="external-ids-editor">
        <summary>
            {{ t(label) }}
            <span class="count">{{ modelValue.length }}</span>
        </summary>
        <ul v-if="modelValue.length > 0" class="rows">
            <!-- The name across the top; under it the boxes take the width and the bin stays on their right -->
            <li
                v-for="(row, index) in modelValue"
                :key="index"
                class="row"
                :class="{ readonly: !row.editable, labelled: row.editable && hasManyFields(row) }"
            >
                <span class="name">
                    <span class="provider">{{ providerLabel(externalKeys.keys ?? [], row.provider) }}</span>
                    <span class="key-type">
                        {{ keyTypeLabel(externalKeys.keys ?? [], row.provider, row.key_type) }}
                    </span>
                </span>
                <div v-if="row.editable" class="values">
                    <div v-for="field in Object.keys(row.values)" :key="field" class="field">
                        <span v-if="hasManyFields(row)" class="field-name">
                            {{ fieldLabel(externalKeys.keys ?? [], row.provider, row.key_type, field) }}
                        </span>
                        <div class="dms-input-wrapper">
                            <input
                                type="text"
                                class="dms-input"
                                :value="row.values[field]"
                                :placeholder="fieldLabel(externalKeys.keys ?? [], row.provider, row.key_type, field)"
                                :aria-label="fieldLabel(externalKeys.keys ?? [], row.provider, row.key_type, field)"
                                @input="editValue(index, field, $event.target.value)"
                            >
                        </div>
                    </div>
                </div>
                <span v-else class="external-id">{{ row.external_id }}</span>
                <!-- A row no module reads cannot be edited, but it can go -->
                <button
                    type="button"
                    class="btn btn-danger btn-icon remove"
                    :title="t('app.externalIds.remove')"
                    :aria-label="t('app.externalIds.remove')"
                    @click="removeRow(index)"
                >
                    <i class="fa-solid fa-trash" aria-hidden="true"></i>
                </button>
            </li>
        </ul>
        <p v-else class="notice">{{ t('app.externalIds.empty') }}</p>

        <!-- Adding: the service, its type when it has more than one, and the boxes once both are known -->
        <div class="add">
            <span class="add-title">{{ t('app.externalIds.addTitle') }}</span>
            <SelectInput
                v-model="newKey"
                name="externalIdKey"
                allow-empty
                :options="keyOptions"
                :placeholder="t('app.externalIds.key')"
                :aria-label="t('app.externalIds.key')"
            />
            <SelectInput
                v-if="newKeyTypes.length > 1"
                v-model="newKeyType"
                name="externalIdKeyType"
                :options="keyTypeOptions"
                :placeholder="t('app.externalIds.keyType')"
                :aria-label="t('app.externalIds.keyType')"
            />
            <div v-for="field in newFields" :key="field" class="field">
                <span v-if="newFields.length > 1" class="field-name">
                    {{ fieldLabel(externalKeys.keys ?? [], newKey, newKeyType, field) }}
                </span>
                <div class="dms-input-wrapper">
                    <input
                        v-model="newValues[field]"
                        type="text"
                        class="dms-input"
                        :placeholder="fieldLabel(externalKeys.keys ?? [], newKey, newKeyType, field)"
                        :aria-label="fieldLabel(externalKeys.keys ?? [], newKey, newKeyType, field)"
                    >
                </div>
            </div>
            <button
                v-if="newFields.length > 0"
                type="button"
                class="btn btn-primary add-button"
                :disabled="!canAdd"
                @click="addRow"
            >
                <i class="fa-solid fa-plus" aria-hidden="true"></i> {{ t('app.externalIds.add') }}
            </button>
        </div>
    </details>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import SelectInput from '@doubledot/dmsc/components/form/inputs/selectInput.vue';
import { fieldLabel, keyTypeLabel, providerLabel } from '../externalLinks.js';
import { useExternalKeysStore } from '../stores/externalKeys.js';
import { useToastStore } from '../stores/toasts.js';

const props = defineProps({
    //songs, albums, artists or genres: the keys offered are the ones that have a key type for it
    entity: { type: String, required: true },
    //The external_ids rows as the API sends them: v-model
    modelValue: { type: Array, required: true },
    //The i18n key of the head of the fold
    label: { type: String, required: true }
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const externalKeys = useExternalKeysStore();
const toasts = useToastStore();
//The key and key type chosen to add, and the value of each field of that key type
const newKey = ref(null);
const newKeyType = ref(null);
const newValues = ref({});

onMounted(async function () {
    try {
        await externalKeys.loadExternalKeys();
    } catch (error) {
        toasts.showError(error);
    }
});

//The key types of one key that hold the entity, in the order of the key
function keyTypesOf(key) {
    const names = [];
    for (const name of Object.keys(key.key_types)) {
        if (key.key_types[name].entities.includes(props.entity)) {
            names.push(name);
        }
    }
    return names;
}

const keyOptions = computed(function () {
    const options = [];
    for (const key of externalKeys.keys ?? []) {
        if (keyTypesOf(key).length > 0) {
            options.push({
                value: key.name,
                label: providerLabel(externalKeys.keys ?? [], key.name)
            });
        }
    }
    return options;
});

const chosenKey = computed(function () {
    for (const key of externalKeys.keys ?? []) {
        if (key.name === newKey.value) {
            return key;
        }
    }
    return null;
});

const newKeyTypes = computed(function () {
    if (chosenKey.value === null) {
        return [];
    }
    return keyTypesOf(chosenKey.value);
});

const keyTypeOptions = computed(function () {
    const options = [];
    for (const name of newKeyTypes.value) {
        options.push({
            value: name,
            label: keyTypeLabel(externalKeys.keys ?? [], newKey.value, name)
        });
    }
    return options;
});

//The fields to fill once the key type is known
const newFields = computed(function () {
    if (chosenKey.value === null || newKeyType.value === null) {
        return [];
    }
    return chosenKey.value.key_types[newKeyType.value].fields;
});

const canAdd = computed(function () {
    if (newFields.value.length === 0) {
        return false;
    }
    for (const field of newFields.value) {
        const text = newValues.value[field];
        if (text === undefined || text.trim() === '') {
            return false;
        }
    }
    return true;
});

//A key with one key type for the entity chooses it alone
watch(newKey, function () {
    newValues.value = {};
    if (newKeyTypes.value.length === 1) {
        newKeyType.value = newKeyTypes.value[0];
    } else {
        newKeyType.value = null;
    }
});

watch(newKeyType, function () {
    newValues.value = {};
});

//A key type with more than one field names each box: the placeholder goes once something is typed
function hasManyFields(row) {
    return Object.keys(row.values).length > 1;
}

//An edited row is a manual one
function editValue(index, field, text) {
    const rows = [];
    for (let i = 0; i < props.modelValue.length; i++) {
        const row = props.modelValue[i];
        if (i === index) {
            const values = { ...row.values };
            values[field] = text;
            rows.push({
                ...row,
                source: 'manual',
                values: values
            });
        } else {
            rows.push(row);
        }
    }
    emit('update:modelValue', rows);
}

function removeRow(index) {
    const rows = [];
    for (let i = 0; i < props.modelValue.length; i++) {
        if (i !== index) {
            rows.push(props.modelValue[i]);
        }
    }
    emit('update:modelValue', rows);
}

//The new row goes at the end
function addRow() {
    const values = {};
    for (const field of newFields.value) {
        values[field] = newValues.value[field].trim();
    }
    const rows = [...props.modelValue];
    rows.push({
        provider: newKey.value,
        key_type: newKeyType.value,
        external_id: null,
        source: 'manual',
        values: values,
        url: null,
        editable: true
    });
    emit('update:modelValue', rows);
    newKey.value = null;
}
</script>
