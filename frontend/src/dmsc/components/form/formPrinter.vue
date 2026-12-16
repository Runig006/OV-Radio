<template>
    <div class="dms-form-printer grid">
        <template v-for="field in schemaClean" :key="field.computedKey">

            <!-- Array form -->
            <div v-if="field.type === 'array'"
                class="dms-form-printer-sub"
                :class="[getColumnClass(field?.style?.columns), field.style?.class]"
                v-bind="resolveDynamic(field.attrs, field)">
                <formPrinter v-for="(subit, index) in getArray(root, field.computedKey)"
                    :key="`${field.computedKey}-${index}`"
                    :schema="field.fields" :item="subit" :root="root"
                    :parentName="field.computedKey"
                    :index="index"
                    :registered-components="registeredComponents"
                    :class="[getColumnClass(field?.subStyle?.columns), field.subFormStyle?.class]"
                    v-bind="resolveDynamic(field.subAttrs, field)" />
            </div>

            <!-- Wrapper -->
            <div v-else-if="field.type === 'wrapper'"
                class="dms-form-printer-wrapper"
                :class="[getColumnClass(field?.style?.columns), field.style?.class]"
                v-bind="resolveDynamic(field.attrs, field)">
                <formPrinter
                    :schema="field.fields"
                    :item="item"
                    :root="root"
                    :index="index"
                    :registered-components="registeredComponents"
                    :class="[getColumnClass(field?.subStyle?.columns), field.subFormStyle?.class]"
                    v-bind="resolveDynamic(field.subAttrs, field)" />
            </div>

            <!-- Html -->
            <component v-else-if="isHtmlElement(field.type)" 
                :is="field.type" 
                class="dms-form-printer-html"
                :class="[getColumnClass(field?.style?.columns), field.style?.class]"
                v-bind="resolveDynamic(field.attrs, field)">
                <template v-if="field.html">
                    <span v-html="resolveDynamic(field.html, field)"></span>
                </template>
                <template v-else-if="field.content">
                    {{ field.content }}
                </template>
            </component>

            <!-- Custom Vue Components-->
            <div
                v-else-if="registeredComponents && registeredComponents[field.type]"
                class="dms-form-printer-component"
                :class="[getColumnClass(field?.style?.columns), field.style?.class]"
                >
                <component
                    :is="registeredComponents[field.type]"
                    :root="root"
                    :path="field.computedKey"
                    :name="field.computedKey"
                    :modelValue="getValue(root, field.computedKey)"
                    @update:modelValue="setValue({ name: field.computedKey, value: $event })"
                    v-bind="resolveDynamic(field.attrs, field)"
                />
            </div>

            <!-- A field: its name and hint on the left, the input on the right -->
            <FieldRow v-else
                class="dms-form-printer-field"
                :class="[getColumnClass(field?.style?.columns), field.style?.class]"
                :label="field.label"
                :hint="field.hint ?? null"
                :name="field.computedKey"
                :wide="!NARROW_TYPES.includes(field.type)">
                <wrappedField :options="buildInputOptions(field)" :modelValue="getValue(root, field.computedKey)" @update:dmsField="setValue" />
            </FieldRow>
        </template>
    </div>
</template>

<script setup>
import formPrinter from './formPrinter.vue'
import wrappedField from '@doubledot/dmsc/components/form/wrappedField.vue'
import FieldRow from '@/components/form/FieldRow.vue'
import { computed, unref } from 'vue'
import { useI18n } from 'vue-i18n'

const htmlElements = ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'span', 'div', 'hr', 'br', 'strong', 'em', 'b', 'i', 'a', 'label', 'small', 'blockquote', 'pre', 'code']

//The inputs that keep their own size; the rest take the room left in the row
const NARROW_TYPES = ['checkbox', 'number']

const { t } = useI18n()

const props = defineProps({
    schema: { type: Array, required: true },
    item: { type: Object, required: true },
    root: { type: Object, required: false },
    parentName: { type: String, required: false },
    index: { type: Number, required: false },
    registeredComponents: { type: Object, default: () => ({}) },
})

const root = computed(() => props.root ?? props.item)

function resolveHidden(hidden, field) {
    const ctx = {
        field,
        root: root.value,
        item: props.item,
        index: props.index ?? -1,
        parentName: props.parentName,
    }
    if (typeof hidden === 'function') {
        return hidden(ctx)
    }
    return unref(hidden)
}

const schemaClean = computed(() =>
    (normalizedSchema.value ?? []).reduce((acc, f, i) => {
        const name = f.name ?? f.type + " " + i
        const field = {
            ...f,
            name,
            label: f.label ?? name,
            computedKey: props.parentName ? `${props.parentName}[${props.index}].${name}` : name,
        }

        if (!resolveHidden(field.hidden, field)) {
            acc.push(field)
        }

        return acc
    }, [])
)

const normalizedSchema = computed(() => {
  return (props.schema ?? []).map(normalizeField)
})

function normalizeField(field) {
    if (!field.form) {
        return field
    }

    return {
        ...field,
        ...field.form,
        form: undefined,
    }
}

// --- paths a.b[0].c ---
function parsePath(path) {
    const tokens = []
    path.replace(/\[(\d+)\]/g, '.$1')
        .split('.')
        .forEach(p => { if (p !== '') tokens.push(isNaN(p) ? p : Number(p)) })
    return tokens
}
function getValue(obj, path) {
    return parsePath(path).reduce((acc, key) => (acc == null ? acc : acc[key]), obj)
}

function getArray(obj, path) {
    const v = getValue(obj, path);
    return Array.isArray(v) ? v : []
}

//Sets
function setValue(event) {
    setValueByPath(root.value, event.name, event.value)
}
function setValueByPath(obj, path, value) {
    const parts = parsePath(path)
    let cur = obj
    for (let i = 0; i < parts.length - 1; i++) {
        const k = parts[i]
        const next = parts[i + 1]
        if (cur[k] == null) {
            cur[k] = Number.isInteger(next) ? [] : {}
        }
        cur = cur[k]
    }
    cur[parts[parts.length - 1]] = value
}


//The row draws the label and the hint, so the input only keeps the label for screen readers and validation
function buildInputOptions(field) {
    const options = {
        ...field,
        ariaLabel: field.ariaLabel ?? t(field.label),
        customValidationTexts: {
            fieldLabel: field.label,
            ...field.customValidationTexts,
        },
    }
    delete options.label
    delete options.hint
    return options
}

//HTML Functions
function getColumnClass(cols) {
    if (!cols) {
        return ' g-col-12'
    }
    let acc = ''
    for (const [bp, span] of Object.entries(cols)) {
        const prefix = bp === 'default' ? '' : `${bp}-`
        acc += ` g-col-${prefix}${span}`
    }
    return acc
}

function isHtmlElement(type) {
    return htmlElements.includes(type);
}

function resolveDynamic(input, field) {
    const ctx = {
        field,
        root: root.value,
        item: props.item,
        index: props.index ?? -1,
        parentName: props.parentName,
    }
    if (typeof input === 'function') {
        return input(ctx)
    }

    if (Array.isArray(input)) {
        return input.map(v => resolveDynamic(v, field))
    }

    if (input && typeof input === 'object') {
        const out = {}
        for (const [k, v] of Object.entries(input)) {
            out[k] = resolveDynamic(v, field)
        }
        return out
    }
    return input
}
</script>
