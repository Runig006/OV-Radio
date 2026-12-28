import { textOr } from './i18n.js';

const LANGUAGE_FIELD = 'language';
const FALLBACK_LANGUAGE = 'en';

//The links of an entity, in the order of the keys; a key without icon or url gives no link. Of a key with a language
//field, the row in the user's language, else the English one, else the first
export function linksOf(externalIds, language, keys) {
    const links = [];
    for (const key of keys) {
        if (!key.icon) {
            continue;
        }
        const row = chooseExternalIdRow(externalIds, key, language);
        if (row !== null && row.url) {
            links.push({
                provider: key.name,
                icon: key.icon,
                url: row.url
            });
        }
    }
    return links;
}

//The key of a provider by its name, or null when there is none
function findKey(keys, provider) {
    for (const key of keys) {
        if (key.name === provider) {
            return key;
        }
    }
    return null;
}

//The name of a provider in the current locale, or the provider itself when there is no key or no text
export function providerLabel(keys, provider) {
    const key = findKey(keys, provider);
    if (key === null) {
        return provider;
    }
    return textOr(key.module + ".externalKeys['" + provider + "'].name", provider);
}

//The label of a key type of a provider in the current locale, from the texts of the module that declares the key type,
//or the key type itself
export function keyTypeLabel(keys, provider, keyType) {
    const key = findKey(keys, provider);
    if (key === null || key.key_types[keyType] === undefined) {
        return keyType;
    }
    return textOr(key.key_types[keyType].module + ".externalKeys['" + provider + "'].key_types['" + keyType + "'].label", keyType);
}

//The label of a field of a key type of a provider in the current locale, from the texts of the module that declares the
//key type, or the field itself
export function fieldLabel(keys, provider, keyType, field) {
    const key = findKey(keys, provider);
    if (key === null || key.key_types[keyType] === undefined) {
        return field;
    }
    const path = key.key_types[keyType].module + ".externalKeys['" + provider + "'].key_types['" + keyType + "'].fields['" + field + "']";
    return textOr(path, field);
}

//The first row of the key, or the one that ranks better when it has a language field
function chooseExternalIdRow(externalIds, key, language) {
    let chosen = null;
    for (const row of externalIds) {
        if (row.provider !== key.name) {
            continue;
        }
        if (chosen === null || rankOf(row, key, language) > rankOf(chosen, key, language)) {
            chosen = row;
        }
    }
    return chosen;
}

//2 for the language of the user, 1 for English, else 0; every row ranks 0 when no language field
function rankOf(row, key, language) {
    if (row.values === null) {
        return 0;
    }
    const keyType = key.key_types[row.key_type];
    if (keyType === undefined) {
        return 0;
    }
    if (!keyType.fields.includes(LANGUAGE_FIELD)) {
        return 0;
    }
    const rowLanguage = row.values[LANGUAGE_FIELD];
    if (rowLanguage === language) {
        return 2;
    }
    if (rowLanguage === FALLBACK_LANGUAGE) {
        return 1;
    }
    return 0;
}
