import { defineStore } from 'pinia';
import { ref } from 'vue';

//The small window a song card opens: which song, and where its card is on the screen so it opens beside it
export const useSongWindowStore = defineStore('songWindow', function () {
    const songId = ref(null);
    const anchor = ref(null);
    //The ids of the list the card is in, when its window can pick songs; null otherwise
    const listIds = ref(null);

    function open(id, rect, list) {
        songId.value = id;
        anchor.value = { top: rect.top, left: rect.left, right: rect.right, bottom: rect.bottom };
        listIds.value = list;
    }

    function close() {
        songId.value = null;
        anchor.value = null;
        listIds.value = null;
    }

    return {
        songId,
        anchor,
        listIds,
        open,
        close
    };
});
