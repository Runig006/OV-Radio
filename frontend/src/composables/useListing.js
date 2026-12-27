import { computed, onBeforeUnmount, toValue, watch } from 'vue';
import { useListingsStore } from '../stores/listings.js';

//A list of the listings store, open while the component lives. key, source and query can be values, refs or getters:
//a new key or query opens the list again and closes the one of the old key. isActive, when given, keeps it open only
//while it is true (a dialog, a tab)
export function useListing(key, source, query, isActive) {
    const listings = useListingsStore();
    let openedKey = null;

    const listing = computed(function () {
        return listings.of(toValue(key));
    });
    const rows = computed(function () {
        return listings.rowsOf(toValue(key));
    });

    //The same key and query again (a computed query made anew) does not read the list again
    watch(function () {
        return JSON.stringify([toValue(key), toValue(source), toValue(query), isOn()]);
    }, sync, { immediate: true });

    onBeforeUnmount(function () {
        closeOpened(null);
    });

    function isOn() {
        if (isActive === undefined) {
            return true;
        }
        return toValue(isActive);
    }

    function sync() {
        const nextKey = isOn() ? toValue(key) : null;
        closeOpened(nextKey);
        openedKey = nextKey;
        if (nextKey !== null) {
            listings.open(nextKey, toValue(source), toValue(query));
        }
    }

    function closeOpened(nextKey) {
        if (openedKey !== null && openedKey !== nextKey) {
            listings.close(openedKey);
        }
    }

    //Reads again the rows there are, from the top
    function refresh() {
        return listings.refresh(toValue(key));
    }

    return {
        listing,
        rows,
        refresh
    };
}
