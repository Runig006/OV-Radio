export function sameArray(a, b) {
    if (a === b) {
        return true
    }
    if (!Array.isArray(a) || !Array.isArray(b)) {
        return false
    }
    if (a.length !== b.length) {
        return false
    }
    for (let i = 0; i < a.length; i++) {
        const aa = a[i];
        const bb = b[i];
        if (typeof aa === 'object' && aa !== null) {
            if (!bb || aa.id !== bb.id || aa.desc !== bb.desc) {
                return false;
            }
        } else if (aa !== bb) {
            return false;
        }
    }
    return true
}

export function sameJSON(a, b) {
    if (a === b){
        return true
    }
    if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) {
        return false
    }
    const aKeys = Object.keys(a);
    const bKeys = Object.keys(b);
    if (aKeys.length !== bKeys.length) {
        return false
    }
    for (const key of aKeys) {
        const va = a[key];
        const vb = b[key];
        const ta = typeof va;
        const tb = typeof vb;
        if (ta !== tb) {
            return false
        }
        if (ta === 'object') {
            if (!sameJSON(va, vb)) {
                return false
            }
        } else if (va !== vb) {
            return false
        }
    }
    return true
}

export function slugify(str) {
    return String(str || '')
        .normalize('NFD')
        .replace(/[\u0300-\u036f]/g, '')
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/(^-|-$)/g, '')
}

//The values of the ref of a source as one text: a list of objects (files) gives their names, joined with ', '; any
//other value goes as it is, and the parts are joined with a space
export function refText(ref) {
    const parts = [];
    for (const value of Object.values(ref)) {
        if (Array.isArray(value)) {
            const names = [];
            for (const item of value) {
                names.push(item.name);
            }
            parts.push(names.join(', '));
        } else {
            parts.push(value);
        }
    }
    return parts.join(' ');
}

//The external ids as the save takes them: the values of an editable row, the external id of the others
export function externalIdsPayload(rows) {
    const payload = [];
    for (const row of rows) {
        const item = {
            provider: row.provider,
            key_type: row.key_type,
            source: row.source
        };
        if (row.editable) {
            item.values = row.values;
        } else {
            item.external_id = row.external_id;
        }
        payload.push(item);
    }
    return payload;
}

//The most rows a search of the library gives at once
const MAX_SUGGESTIONS = 20;

//A search of one kind of the library: the rows that match, as {id, name}
export function makeSearch(store) {
    return async function (query) {
        const rows = await store.search(query ?? '', MAX_SUGGESTIONS);
        const options = [];
        for (const row of rows) {
            const option = {
                id: row.id,
                name: row.name
            };
            options.push(option);
        }
        return options;
    };
}

//The form's rows of some ids, in their order; an id the store does not have yet is kept as its id alone
export function formRows(byId, ids) {
    const rows = [];
    for (const id of ids) {
        const row = byId[id];
        if (row === undefined) {
            const emptyRow = {
                id: id,
                name: ''
            };
            rows.push(emptyRow);
        } else {
            rows.push(row);
        }
    }
    return rows;
}

//A date of the API: it sends UTC without a zone mark, which the browser would take as local time
export function parseApiDate(value) {
    const zoned = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z';
    return new Date(zoned);
}

//A date and time of the API as the person reads them
export function formatApiDateTime(value, locale) {
    return parseApiDate(value).toLocaleString(locale);
}

//Only the day of a date of the API
export function formatApiDate(value, locale) {
    return parseApiDate(value).toLocaleDateString(locale);
}

//Only the time of a date of the API
export function formatApiTime(value, locale) {
    return parseApiDate(value).toLocaleTimeString(locale);
}

//The ids of some rows, in their order
export function idsOf(rows) {
    const ids = [];
    for (const row of rows) {
        ids.push(row.id);
    }
    return ids;
}

//A number of a form as the text field shows it; nothing is an empty field
export function numberToText(value) {
    return value === null || value === undefined ? '' : String(value);
}

//An empty field is null; a text that is not a number goes as it is, so the API answers it
export function textToNumber(text) {
    if (text === '' || text === null) {
        return null;
    }
    const number = Number(text);
    return Number.isNaN(number) ? text : number;
}
