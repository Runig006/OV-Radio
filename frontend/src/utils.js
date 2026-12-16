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

//The values of the ref of a source as one text: a list of objects (files) gives their names, joined with ', '; any other
//value goes as it is, and the parts are joined with a space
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
