import { i18n } from './i18n.js';

//What an ApiError says on the screen: its status and its detail
export function getApiErrorText(error) {
    return i18n.global.t('app.error', {
        status: error.statusCode,
        detail: error.detail
    });
}

//A code of the API into the text its section of the locale has for it; a code without a text is shown as it comes
export function translateErrorCode(code, section) {
    const key = section + '.' + code;
    return i18n.global.te(key) ? i18n.global.t(key) : code;
}

//{'sources.0.reference': 'mix'} into {'sources.0.reference': the text of the code}
export function translateErrors(errors, section) {
    const texts = {};
    for (const [field, code] of Object.entries(errors)) {
        texts[field] = translateErrorCode(code, section);
    }
    return texts;
}
