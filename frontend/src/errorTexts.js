import { i18n } from './i18n.js';

//What an ApiError says on the screen: its status and its detail as the backend wrote them; a detail that is not text (the
//validation of a 422 sends a list) goes as JSON. A 403 without a detail says it is not allowed
export function getApiErrorText(error) {
    let detail = error.detail;
    if (typeof detail !== 'string') {
        detail = detail === undefined || detail === null ? '' : JSON.stringify(detail);
    }
    if (error.statusCode === 403 && detail === '') {
        return i18n.global.t('crud.forbidden');
    }
    return i18n.global.t('app.error', {
        status: error.statusCode,
        detail: detail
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
