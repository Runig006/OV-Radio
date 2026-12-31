<template>
    <StateMessage
        v-if="listing.error !== null"
        can-retry
        :is-inline="isInline"
        :is-busy="listing.isLoading"
        @retry="listings.refresh(listingKey)"
    />
    <InfiniteScroll
        :disabled="!listings.hasMore(listingKey) || listing.error !== null"
        :loading="listing.isLoading"
        :is-refreshing="listing.isRefreshing"
        @load-more="listings.loadMore(listingKey)"
    />
</template>

<script setup>
import { computed } from 'vue';
import InfiniteScroll from './InfiniteScroll.vue';
import StateMessage from './StateMessage.vue';
import { useListingsStore } from '../stores/listings.js';

//The end of a list of the listings store: asks for its next stretch near the screen; a read that failed shows the key
//that tries again, the toast said what failed
const props = defineProps({
    listingKey: {
        type: String,
        required: true
    },
    //In a dialog or a sheet the retry is one more line of it
    isInline: {
        type: Boolean,
        default: false
    }
});

const listings = useListingsStore();

const listing = computed(function () {
    return listings.of(props.listingKey);
});
</script>
