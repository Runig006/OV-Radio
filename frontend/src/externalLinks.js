//The group that holds the language of an article, and the language taken when the user's one has no article
const LANGUAGE_GROUP = 'language';
const FALLBACK_LANGUAGE = 'en';

//The links of an entity, in the order of the keys; a key without icon or url gives no link. Of a key with a language
//group, the id in the language, else the English one, else the first
export function linksOf(externalIds, language, keys) {
    const links = [];
    for (const key of keys) {
        if (!key.url || !key.icon) {
            continue;
        }
        const externalId = chooseExternalId(externalIds, key, language);
        if (externalId !== null) {
            links.push({
                provider: key.name,
                icon: key.icon,
                url: buildUrl(key, externalId.external_id)
            });
        }
    }
    return links;
}

//The address of one external id, or null when no key of the provider has a url
export function buildExternalUrl(keys, provider, externalId) {
    for (const key of keys) {
        if (key.name === provider && key.url) {
            return buildUrl(key, externalId);
        }
    }
    return null;
}

//The first id of the key, or the one that ranks better when it has a language group
function chooseExternalId(externalIds, key, language) {
    let chosen = null;
    for (const externalId of externalIds) {
        if (externalId.provider !== key.name) {
            continue;
        }
        if (chosen === null || rankOf(externalId, key, language) > rankOf(chosen, key, language)) {
            chosen = externalId;
        }
    }
    return chosen;
}

//2 for the language of the user, 1 for English, else 0; every id ranks 0 when the key has no language group
function rankOf(externalId, key, language) {
    const languageIndex = key.groups.indexOf(LANGUAGE_GROUP);
    if (languageIndex === -1) {
        return 0;
    }
    const articleLanguage = splitValues(externalId.external_id, key.groups.length)[languageIndex];
    if (articleLanguage === language) {
        return 2;
    }
    if (articleLanguage === FALLBACK_LANGUAGE) {
        return 1;
    }
    return 0;
}

//The address of the key with each {group} replaced by its value
function buildUrl(key, externalId) {
    const values = splitValues(externalId, key.groups.length);
    let url = key.url;
    for (let i = 0; i < key.groups.length; i++) {
        url = url.replaceAll('{' + key.groups[i] + '}', values[i]);
    }
    return url;
}

//The value of each group: the external id is cut at its colons, only the last value keeps the colons it has
function splitValues(externalId, groupCount) {
    const values = [];
    let rest = externalId;
    for (let i = 0; i < groupCount - 1; i++) {
        const cut = rest.indexOf(':');
        values.push(rest.slice(0, cut));
        rest = rest.slice(cut + 1);
    }
    values.push(rest);
    return values;
}
