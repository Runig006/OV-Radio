import { defineRule, configure } from 'vee-validate';
import * as rules from '@vee-validate/rules';

import { i18n } from './i18n'


for (const rule of Object.keys(rules)) {
    //The module also exports itself as default and all: they are not rules
    if (rule === 'default' || rule === 'all') {
        continue;
    }
    defineRule(rule, rules[rule]);
}

configure({
    generateMessage: function (context) {
        let message = resolveRuleMessage(context);
        if (message == null) {
            return;
        }
        context.field = resolveFieldLabel(context.name, context.label);
        return prepareString(message, context);
    }
})

function resolveRuleMessage(context) {
    let override = context.label?.rulesMessages?.[context.rule.name]
    return override ?? i18n.global.messages.value[i18n.global.locale.value]?.validations?.[context.rule.name];
}

function resolveFieldLabel(field, label) {
    if (typeof label === 'object' && label) {
        field = label?.fieldLabel ?? field
    }
    else if (typeof label === 'string'){
        field = label;
    }
    switch (true) {
        case i18n.global.te(field):
            return i18n.global.t(field).toLowerCase();
        case i18n.global.te("fields." + field):
            return i18n.global.t("fields." + field).toLowerCase();
        case i18n.global.te("labels." + field):
            return i18n.global.t("labels." + field).toLowerCase();
        case i18n.global.te("form.fields." + field):
            return i18n.global.t("form.fields." + field).toLowerCase();
        case i18n.global.te("form." + field):
            return i18n.global.t("form." + field).toLowerCase();
        default:
            return field;
    }
}

function prepareString(message, context) {
    message = message.replace(
        /(\d:)?{([^}]+)}/g,
        function (match, numericIndex, nameIndex) {
            if (numericIndex == null) {
                return context[nameIndex] ?? '';
            }
            numericIndex = numericIndex.replace(":", "");
            return context.rule?.params[numericIndex] ?? "";
        }
    );
    return message;
}