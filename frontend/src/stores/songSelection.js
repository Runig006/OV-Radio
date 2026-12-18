import { defineStore } from 'pinia';
import { computed, ref } from 'vue';

//The most songs one batch takes: the limit of the API
const MAX_SELECTED = 500;

//The songs picked on one list: the ids in the order they were picked, and the listing they belong to
export const useSongSelectionStore = defineStore('songSelection', function () {
    //Picked ids, in the order they were picked
    const ids = ref([]);
    //The song a range starts from: the last one picked one by one; an Alt or Shift click picks from it to the new one
    const anchorId = ref(null);
    //The listing of stores/listings.js the selection belongs to; a refresh keeps it, a new sort or filter replaces it
    const listing = ref(null);
    //True once a pick was refused for the limit
    const isCapped = ref(false);

    const count = computed(function () {
        return ids.value.length;
    });

    const isActive = computed(function () {
        return ids.value.length > 0;
    });

    function has(id) {
        return ids.value.includes(id);
    }

    //A pick on another list starts the selection over; the same list keeps it, even when it grew meanwhile
    function useList(newListing) {
        if (listing.value !== newListing) {
            ids.value = [];
            anchorId.value = null;
            isCapped.value = false;
        }
        listing.value = newListing;
    }

    //One more pick, unless the limit is there
    function add(id) {
        if (ids.value.length >= MAX_SELECTED) {
            isCapped.value = true;
            return false;
        }
        ids.value.push(id);
        return true;
    }

    //Picks the song, or drops it when it is picked already
    function toggle(id, songListing) {
        useList(songListing);
        anchorId.value = id;
        if (has(id)) {
            remove([id]);
            return;
        }
        add(id);
    }

    //From the anchor to the song, both included, on the list; the anchor stays, so the next range starts from it too.
    //Without an anchor on that list it is a toggle
    function selectRange(id, songListing) {
        useList(songListing);
        const anchorIndex = songListing.ids.indexOf(anchorId.value);
        if (anchorIndex === -1) {
            toggle(id, songListing);
            return;
        }
        const index = songListing.ids.indexOf(id);
        if (index === -1) {
            return;
        }
        const from = Math.min(anchorIndex, index);
        const to = Math.max(anchorIndex, index);
        for (let position = from; position <= to; position += 1) {
            const picked = songListing.ids[position];
            if (!has(picked)) {
                if (!add(picked)) {
                    break;
                }
            }
        }
    }

    //Every loaded song of the list, up to the limit
    function selectAll(songListing) {
        useList(songListing);
        for (const id of songListing.ids) {
            if (!has(id)) {
                if (!add(id)) {
                    break;
                }
            }
        }
    }

    //Takes these ids out of the selection; the anchor stays where it was
    function remove(removeIds) {
        ids.value = ids.value.filter(function (id) {
            return !removeIds.includes(id);
        });
        if (ids.value.length < MAX_SELECTED) {
            isCapped.value = false;
        }
    }

    function clear() {
        ids.value = [];
        anchorId.value = null;
        listing.value = null;
        isCapped.value = false;
    }

    return {
        MAX_SELECTED: MAX_SELECTED,
        ids: ids,
        anchorId: anchorId,
        listing: listing,
        isCapped: isCapped,
        count: count,
        isActive: isActive,
        has: has,
        toggle: toggle,
        selectRange: selectRange,
        selectAll: selectAll,
        remove: remove,
        clear: clear
    };
});
