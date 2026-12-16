<template>
    <span>{{ formatted }}</span>
</template>

<script setup>
import { computed } from 'vue'

//Built on Intl.DateTimeFormat (the original used date-fns).
//format: 'date' | 'datetime' | 'time', an Intl.DateTimeFormat options object,
//or a pattern made of yyyy, MM, dd, HH, mm and ss (e.g. 'dd/MM/yyyy HH:mm')
const props = defineProps({
    getValue: { type: Function, required: true },
    format: { type: [String, Object], default: 'date' },
    locale: { type: String, default: 'es' },
})

const DATE_OPTIONS = { day: '2-digit', month: '2-digit', year: 'numeric' }
const TIME_OPTIONS = { hour: '2-digit', minute: '2-digit', hour12: false }
const TOKENS = /yyyy|MM|dd|HH|mm|ss/g

function resolveLocale() {
    try {
        return Intl.DateTimeFormat.supportedLocalesOf([props.locale]).length ? props.locale : 'es'
    } catch {
        return 'es'
    }
}

function parseDate(raw) {
    if (raw === null || raw === undefined || raw === '') {
        return null
    }
    const date = raw instanceof Date ? raw : new Date(raw)
    return Number.isNaN(date.getTime()) ? null : date
}

function formatPattern(date, pattern, locale) {
    const parts = new Intl.DateTimeFormat(locale, {
        year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
    }).formatToParts(date)
    const values = {}
    for (const part of parts) {
        values[part.type] = part.value
    }
    //Some engines write midnight as 24
    const hour = values.hour === '24' ? '00' : values.hour
    const tokens = { yyyy: values.year, MM: values.month, dd: values.day, HH: hour, mm: values.minute, ss: values.second }
    return pattern.replace(TOKENS, token => tokens[token])
}

const formatted = computed(() => {
    const date = parseDate(props.getValue())
    if (!date) {
        return ''
    }
    const locale = resolveLocale()
    if (props.format && typeof props.format === 'object') {
        return new Intl.DateTimeFormat(locale, props.format).format(date)
    }
    switch (props.format) {
        case 'datetime':
            return new Intl.DateTimeFormat(locale, { ...DATE_OPTIONS, ...TIME_OPTIONS }).format(date)
        case 'time':
            return new Intl.DateTimeFormat(locale, TIME_OPTIONS).format(date)
        case 'date':
            return new Intl.DateTimeFormat(locale, DATE_OPTIONS).format(date)
        default:
            return formatPattern(date, props.format, locale)
    }
})
</script>
