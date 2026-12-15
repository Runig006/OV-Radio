import { defineStore } from 'pinia';
import { computed, ref } from 'vue';

//The most songs one batch takes: the limit of the API
const MAX_SELECTED = 500;

//The songs picked on one list: the ids in the order they were picked, and the ids of that list in screen order
export const useSongSelectionStore = defineStore('songSelection', function () {
    //Picked ids, in the order they were picked
    const ids = ref([]);
    //The song a range starts from: the last one picked one by one; an Alt or Shift click picks from it to the new one
    const anchorId = ref(null);
    //The ids of the list the selection belongs to, in screen order
    const listIds = ref([]);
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
    function useList(list) {
        if (!isSameList(listIds.value, list)) {
            ids.value = [];
            anchorId.value = null;
            isCapped.value = false;
        }
        listIds.value = list;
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
    function toggle(id, list) {
        useList(list);
        anchorId.value = id;
        if (has(id)) {
            remove([id]);
            return;
        }
        add(id);
    }

    //From the anchor to the song, both included, on the list; the anchor stays, so the next range starts from it too.
    //Without an anchor on that list it is a toggle
    function selectRange(id, list) {
        useList(list);
        const anchorIndex = list.indexOf(anchorId.value);
        if (anchorIndex === -1) {
            toggle(id, list);
            return;
        }
        const index = list.indexOf(id);
        if (index === -1) {
            return;
        }
        const from = Math.min(anchorIndex, index);
        const to = Math.max(anchorIndex, index);
        for (let position = from; position <= to; position += 1) {
            const picked = list[position];
            if (!has(picked)) {
                if (!add(picked)) {
                    break;
                }
            }
        }
    }

    //Every loaded song of the list, up to the limit
    function selectAll(list) {
        useList(list);
        for (const id of list) {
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
        listIds.value = [];
        isCapped.value = false;
    }

    return {
        MAX_SELECTED: MAX_SELECTED,
        ids: ids,
        anchorId: anchorId,
        listIds: listIds,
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

//Two lists are the same when one starts with the other: a list only grows by its end, a new sort starts it over
function isSameList(first, second) {
    if (first.length === 0 || second.length === 0) {
        return false;
    }
    const shorter = first.length <= second.length ? first : second;
    const longer = shorter === first ? second : first;
    for (let index = 0; index < shorter.length; index += 1) {
        if (shorter[index] !== longer[index]) {
            return false;
        }
    }
    return true;
}
