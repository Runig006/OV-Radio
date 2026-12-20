import { defineStore } from 'pinia';
import { ref } from 'vue';

//The side panel a song card opens: which song
export const useSongWindowStore = defineStore('songWindow', function () {
    const songId = ref(null);
    //The listing the card is in, when its window can pick songs; null otherwise
    const listing = ref(null);

    function open(id, songListing) {
        songId.value = id;
        listing.value = songListing;
    }

    function close() {
        songId.value = null;
        listing.value = null;
    }

    return {
        songId,
        listing,
        open,
        close
    };
});
