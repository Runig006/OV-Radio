<template>
    <Field :name="name" v-model="valueProxy" :rules="rules"
        :label="customValidationTexts?.fieldLabel || label || name"
        v-slot="{ field, errors }">

        <div class="dms-input-wrapper" :class="[{ 'dms-select-input-multiple': multiple }, style?.classes]">

            <!-- Floating label (top) -->
            <label v-if="label" :for="goodId" :class="style?.labelClasses">
                <span v-html="$t(label)"></span>
                <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
            </label>

            <VueMultiselect
                :id="goodId"
                :name="name"

                v-bind="fieldForMultiselect(field)"
                :model-value="multiselectValue"
                @update:model-value="(val) => onSelect(val, field)"
                :track-by="valueBy"
                :label="textBy"
                :placeholder="placeholder ?? ' '"
                :disabled="disabled"
                :show-labels="false"
                :allow-empty="allowEmpty"
                :multiple="multiple"
                :max-height="maxHeight"
                :open-direction="openDirection"
                :use-teleport="teleport"
                :teleport-target="teleportTarget"
                :content-wrapper-class="teleport ? 'dms-select-dropdown-teleported' : ''"

                :options="normalizedOptions"
                :searchable="taggable || (Array.isArray(options) ? options.length > 10 : true)"
                :internalSearch="Array.isArray(options)"
                @search-change="onSearchChange"
                :loading="searchLoading"
                :showNoResults="true"
                :showNoOptions="true"

                :taggable="isTaggable"
                :tag-placeholder="tagPlaceholder"
                @tag="onAddTag"

                :ariaLabel="ariaLabel || (label ? $t(label) : undefined)"
                :aria-invalid="errors.length > 0 ? 'true' : 'false'"
                :aria-describedby="errors.length > 0 ? errorId : undefined"

                class="dms-input"
                :class="[{
                    disabled: disabled,
                    invalid: errors && errors.length > 0,
                    loading: searchLoading || searchTimer
                }, style?.inputClasses]">

                <!-- Dropdown row — tag options carry { isTag: true, label } instead of the normal shape -->
                <template #option="{ option, search, index, isSelected }">
                    <slot name="option" :option="option" :search="search" :index="index" :isSelected="isSelected">
                        <span class="multiselect__option" :class="{ 'multiselect__option--selected': isSelected }">
                            {{ option.isTag ? option.label : option[textBy] }}
                        </span>
                    </slot>
                </template>

                <!-- Selected value display (single mode) -->
                <template #singleLabel="{ option }">
                    <slot name="singleLabel" :option="option">
                        <span class="multiselect__single">{{ option[textBy] }}</span>
                    </slot>
                </template>

                <!-- Selected tag chips (multiple mode) -->
                <template #tag="{ option, remove }">
                    <slot name="tag" :option="option" :remove="remove">
                        <span class="multiselect__tag">
                            {{ option[textBy] }}
                            <i class="multiselect__tag-icon" @click.stop="remove(option)"></i>
                        </span>
                    </slot>
                </template>

                <!-- Empty-state message — differs while a search is in-flight -->
                <template #noResult="{ search }">
                    <slot name="noResult" :search="search">
                        <span class="multiselect__option">
                            {{ searchLoading || searchTimer ? $t('actions.searching') : $t('actions.noResults') }}
                        </span>
                    </slot>
                </template>

                <template #noOptions>
                    <span class="multiselect__option">
                        {{ taggable ? $t('actions.taggable_hint') : $t('actions.noOptions') }}
                    </span>
                </template>

                <template #spinner>
                    <span class="multiselect__spinner"></span>
                </template>

            </VueMultiselect>

            <!-- Floating label (bottom — CSS moves it up when the input has a value) -->
            <label v-if="label" :for="goodId" class="dms-floating-label" :class="style?.labelClasses">
                <span v-html="$t(label)"></span>
                <span v-if="showRequiredMark" class="dms-required-asterisk">*</span>
            </label>

            <div class="invalid-feedback" v-if="errors.length" :id="errorId" aria-live="polite">
                <p v-for="(err, i) in errors" :key="i">{{ err }}</p>
            </div>

        </div>
    </Field>
</template>

<script setup>
import { computed, ref, watch, onMounted } from 'vue'
import { Field } from 'vee-validate'
import VueMultiselect from 'vue-multiselect'
import { fieldProps, getInputUtils } from './shareThings.js'

// ─── Props & emits ────────────────────────────────────────────────────────────

const emit = defineEmits(['update:modelValue'])

const props = defineProps({
    ...fieldProps,

    // Static array or async function (query) => option[]
    options: {
        type: [Array, Function],
        default: () => [],
    },

    // Which object key holds the unique id / display text
    valueBy: { 
        type: String, 
        default: 'value' 
    },
    textBy: { 
        type: String, 
        default: 'label' 
    },

    // When true, emit/receive plain valueBy values instead of full option objects
    simpleValue: { 
        type: Boolean,
        default: true 
    },

    multiple: { 
        type: Boolean, default: false 
    },
    allowEmpty: { 
        type: Boolean, 
        default: false 
    },

    // Ajax: minimum query length before firing the search function
    minSearchLength: { 
        type: Number, 
        default: 0 
    },

    // Allow the user to create new options by typing
    taggable: { 
        type: Boolean, 
        default: false 
    },
    tagPlaceholder: {
        type: String,
        default: undefined
    },

    // Inside a modal <dialog> the target must be the dialog: the body sits behind its backdrop
    teleport: {
        type: Boolean,
        default: false
    },
    teleportTarget: {
        type: [String, Object],
        default: 'body'
    },

    // 'above' opens the dropdown over the field (a select at the foot of the page); default: below
    openDirection: {
        type: String,
        default: ''
    },

    // What VueMultiselect weighs to open below or above. 336 is the CSS one with the default theme
    // (select-option-height × 7.5 = font-size 16px × 2.8 × 7.5): any less and the list spills past it
    maxHeight: {
        type: Number,
        default: 336
    },
})

// ─── Shared input utilities (id, errorId, valueProxy, requiredMark) ──────────

const { goodId, errorId, valueProxy, showRequiredMark } = getInputUtils(props, emit)

// ─── Options state ────────────────────────────────────────────────────────────

// The live options list shown in the dropdown.
// For static arrays this mirrors props.options directly.
// For Ajax this is populated by search results merged with any selected items.
const sourceOptions = ref(Array.isArray(props.options) ? props.options : [])

// Keep full option objects for every currently-selected value so they survive
// searches that return a different page of results.
const selectedCache = ref(new Map())

// ─── Ajax search state ────────────────────────────────────────────────────────

const searchLoading     = ref(false)  // true while the async options() call is pending
const searchTimerActive = ref(false)  // true during the debounce window before the call fires

let searchTimer = null
let searchToken = 0   // incremented on every new search to discard stale responses

// ─── Value translation ────────────────────────────────────────────────────────

// Convert the external model value (plain id or full object) into the object
// shape that VueMultiselect expects internally.
const multiselectValue = computed(() => {
    const current = valueProxy.value
    const opts    = normalizedOptions.value

    if (props.multiple) {
        if (!current) {
            return []
        }
        return props.simpleValue
            //Chips in the order they were picked: the first one is the one that wins (ported from OV-Radio)
            ? current.map(v => opts.find(o => o[props.valueBy] === v)).filter(o => o !== undefined)
            : current
    } else {
        if (current == null || current === '') return null
        return props.simpleValue
            ? opts.find(o => o[props.valueBy] === current) ?? null
            : current
    }
})

// Ensure every entry in sourceOptions is a proper object.
// Primitive values (e.g. plain strings) are boxed into { valueBy, textBy }.
const normalizedOptions = computed(() => {
    const by   = props.valueBy
    const text = props.textBy
    return sourceOptions.value.map(option =>
        typeof option === 'object' && option !== null
            ? option
            : { [by]: option, [text]: option }
    )
})

// ─── Selection handling ───────────────────────────────────────────────────────

// Called whenever VueMultiselect emits a new value.
// Translates back to simpleValue if needed, updates the cache and vee-validate.
const onSelect = (val, field) => {
    let translated

    if (props.multiple) {
        translated = props.simpleValue ? val.map(v => v[props.valueBy]) : val

        // Rebuild cache from the new selection
        const newCache = new Map()
        for (const opt of val) newCache.set(opt[props.valueBy], opt)
        selectedCache.value = newCache
    } else {
        translated = props.simpleValue ? (val ? val[props.valueBy] : null) : val
        selectedCache.value = val
            ? new Map([[val[props.valueBy], val]])
            : new Map()
    }

    valueProxy.value = translated
    field?.onChange(translated)
}

// Cache the latest vee-validate field so onAddTag can call onSelect without
// needing access to the slot scope.
let currentField = null

// Spread the vee-validate field onto VueMultiselect but suppress its native
// onChange/onInput so we control exactly when validation fires.
const fieldForMultiselect = (field) => {
    currentField = field
    return { ...field, onChange: () => {}, onInput: () => {} }
}

// ─── Tagging ──────────────────────────────────────────────────────────────────

// Only enable the "create tag" option when no Ajax call is pending/in-flight.
// This prevents phantom tags from being created while results are still loading.
const isTaggable = computed(() => {
    if (!props.taggable) {
        return false
    }
    if (typeof props.options === 'function') {
        return !searchTimerActive.value && !searchLoading.value
    }
    return true
})

// Fired by VueMultiselect when the user confirms a new tag.
// Creates a synthetic option, registers it in sourceOptions & selectedCache,
// then delegates to onSelect so simpleValue translation and vee-validate work normally.
const onAddTag = (searchQuery) => {
    const newOption = {
        [props.valueBy]: searchQuery,
        [props.textBy]:  searchQuery,
    }

    // Prepend the new option so multiselectValue can resolve it immediately
    sourceOptions.value = [
        newOption,
        ...sourceOptions.value.filter(o => o[props.valueBy] !== searchQuery),
    ]

    const newSelection = props.multiple
        ? [...(multiselectValue.value || []), newOption]
        : newOption

    onSelect(newSelection, currentField)
}

// ─── Ajax search ──────────────────────────────────────────────────────────────

// Merge incoming API results with currently-selected items so selected tags
// are never evicted from sourceOptions when a new page of results arrives.
const mergeWithSelected = (newOptions) => {
    if (!selectedCache.value.size) {
        return newOptions
    }
    const by     = props.valueBy
    const newIds = new Set(newOptions.map(o => o[by]))
    const kept   = [...selectedCache.value.values()].filter(o => !newIds.has(o[by]))
    return [...kept, ...newOptions]
}

// Called on every keystroke by VueMultiselect's internal search.
// No-ops for static arrays (VueMultiselect handles filtering internally).
const onSearchChange = (query) => {
    if (Array.isArray(props.options)) {
        return
    }

    // While waiting for results, show only already-selected items so the
    // dropdown appears empty to the user (selected items are filtered out).
    sourceOptions.value = [...selectedCache.value.values()]

    if (query.length < props.minSearchLength) {
        return
    }

    // Debounce: reset the timer on every keystroke
    if (searchTimer) {
        clearTimeout(searchTimer)
    }

    searchTimerActive.value = true
    searchTimer = setTimeout(async () => {
        searchTimerActive.value = false

        const token = ++searchToken
        searchLoading.value = true

        try {
            const result = await props.options(query)
            if (token !== searchToken) {
                return  // stale — a newer search superseded this one
            }
            sourceOptions.value = mergeWithSelected(Array.isArray(result) ? result : [])
        } catch {
            if (token === searchToken) {
                sourceOptions.value = [...selectedCache.value.values()]
            }
        } finally {
            if (token === searchToken) {
                searchLoading.value = false
                searchTimer = null
            }
        }
    }, 300)
}

// ─── Watchers & lifecycle ─────────────────────────────────────────────────────

// Keep sourceOptions in sync when a static array prop changes at runtime
watch(
    () => props.options,
    (val) => { sourceOptions.value = Array.isArray(val) ? val : [] },
    { immediate: true }
)

// For Ajax mode, trigger an initial empty search so the dropdown is populated
// on first open without the user having to type anything.
onMounted(() => {
    if (typeof props.options === 'function') {
        onSearchChange('')
    }
})
</script>
