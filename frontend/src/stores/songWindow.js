import { defineStore } from 'pinia';
import { ref } from 'vue';

//The small window a song card opens: which song, and where its card is on the screen so it opens beside it
export const useSongWindowStore = defineStore('songWindow', function () {
    const songId = ref(null);
    const anchor = ref(null);
    //The listing the card is in, when its window can pick songs; null otherwise
    const listing = ref(null);

    function open(id, rect, songListing) {
        songId.value = id;
        anchor.value = { top: rect.top, left: rect.left, right: rect.right, bottom: rect.bottom };
        listing.value = songListing;
    }

    function close() {
        songId.value = null;
        anchor.value = null;
        listing.value = null;
    }

    return {
        songId,
        anchor,
        listing,
        open,
        close
    };
});
