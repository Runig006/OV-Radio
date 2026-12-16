import { computed } from 'vue'
import {slugify} from '@doubledot/dmsc/js/utils.js'

export const fieldProps = {
    modelValue: {
        required: true
    },
    name: {
        type: String,
        required: true
    },
    id: {
        type: String
    },
    label: {
        type: String
    },
    placeholder: {
        type: String,
        default: ' '
    },
    disabled: {
        type: Boolean,
        default: false
    },
    ariaLabel: {
        type: String
    },
    customValidationTexts:{
        type: Object,
        default: () => ({
            rulesMessages: null,
            fieldLabel: null,
        })
    },
    autoRequiredMode:{
        type: Number, //-1 auto, 0 disable, 1 forced
        default: -1
    },
    validateErrors: {
        type: Array, default: () => []
    },
    style: {
        type: Object,
        default: () => ({
            columns: null,
            classes: null,
            inputClasses: null,
            labelClasses: null,
        })
    },
    rules: {
        type: [String, Object, Function, Array],
        default: null
    },
}

export function getInputUtils(props, emit = null) {
    const goodId = computed(() => {
        if (props.id) {
            return props.id;
        }
        return slugify(props.name);
    });
    const errorId = computed(() => `${goodId.value}-errors`);
    const valueProxy = computed({
        get: () => props.modelValue,
        set: v => emit('update:modelValue', v),
    })
    const showRequiredMark = computed(() => resolveAutoRequiredMark(props.rules, props.autoRequiredMode))

    return {
        goodId,
        errorId,
        valueProxy,
        showRequiredMark,
    }
}

export function resolveAutoRequiredMark(rules, autoRequiredMode) {
    const mode = Number(autoRequiredMode)
    if (mode === 1) {
        return true
    }
    if (mode === 0) {
        return false
    }
    // mode === -1 (or anything else): infer from rules
    return rulesHaveRequired(rules)
}

export function rulesHaveRequired(rules) {
    if (!rules) {
        return false
    }

    if (typeof rules === 'string') {
        // vee-validate string rules: "required|min:2|max:35"
        return rules
            .split('|')
            .map(s => s.trim())
            .filter(Boolean)
            .some(part => part.split(':')[0] === 'required')
    }

    if (Array.isArray(rules)) {
        return rules.some(r => rulesHaveRequired(r))
    }

    if (typeof rules === 'object') {
        // object rules: { required: true, min: 2 }
        if (!Object.prototype.hasOwnProperty.call(rules, 'required')) {
            return false
        }
        const v = rules.required
        return v !== false && v != null
    }
    return false
}

// Backwards-compatible helper (older callers used requiredMark: true/false/null)
export function resolveRequiredMark(rules, requiredMark) {
    if (requiredMark === true) {
        return true
    }
    if (requiredMark === false) {
        return false
    }
    return rulesHaveRequired(rules)
}
