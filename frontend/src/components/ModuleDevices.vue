<template>
    <AppSheet
        class="module-devices"
        :title="t('radio.settings.devices.title')"
        icon="note"
        :intro="t('radio.settings.devices.intro')"
    >
        <div class="body">
            <p v-if="isEmpty" class="notice">
                <span class="lcd-tag dim">{{ t('app.form.nothing') }}</span>
                <span>{{ t('radio.settings.devices.empty') }}</span>
            </p>
            <ul v-else-if="isLoaded" class="spines">
                <li
                    v-for="device in devices"
                    :key="device.id"
                    class="spine"
                    :class="'ov-shell-' + (device.id % 8)"
                >
                    <span class="label">
                        <span class="title">{{ device.name }}</span>
                        <span class="sub">{{ connectionText(device) }}</span>
                    </span>
                    <IconButton
                        icon="trash"
                        variant="danger"
                        :label="t('radio.settings.devices.remove')"
                        @click="askRemove(device)"
                    />
                </li>
                <li
                    v-for="found in foundDevices"
                    :key="'found:' + found.device_key"
                    class="spine"
                    :class="FOUND_SHELL_CLASS"
                >
                    <span class="label">
                        <span class="title">{{ found.name }}</span>
                        <span class="sub">{{ t('radio.settings.devices.found') }}</span>
                    </span>
                    <IconButton
                        icon="plus"
                        variant="primary"
                        :label="t('radio.settings.devices.save')"
                        :disabled="isSaving(found.device_key)"
                        @click="saveFound(found)"
                    />
                </li>
            </ul>
            <ListingScroll :listing-key="listingKey" is-inline />
        </div>
        <ConfirmDialog
            v-model="isRemoveOpen"
            :title="removeTitle"
            :text="t('radio.settings.devices.removeText')"
            :confirm-text="t('radio.settings.devices.remove')"
            icon="trash"
            :is-busy="isRemoving"
            @confirm="removeDevice"
        />
    </AppSheet>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import AppSheet from './AppSheet.vue';
import ConfirmDialog from './ConfirmDialog.vue';
import IconButton from './IconButton.vue';
import ListingScroll from './ListingScroll.vue';
import { deleteDevice, findFoundDevices, saveFoundDevice } from '../api/devices.js';
import { useBusyKeys, useBusyRequest } from '../composables/useBusyRequest.js';
import { useListing } from '../composables/useListing.js';
import { useToastStore } from '../stores/toasts.js';
import { useWsStore } from '../stores/ws.js';

//The WS kind that says a speaker changed, saved or not
const WS_KIND = 'devices';
//The shell of a speaker that is not saved: the grey one
const FOUND_SHELL_CLASS = 'ov-shell-failed';

//The speakers of a module: the saved ones, from a list the server cuts, and then the ones it finds now and nobody
//saved. The WS says when to read them again
const props = defineProps({
    moduleName: { type: String, required: true }
});

const { t } = useI18n();
const toasts = useToastStore();
const ws = useWsStore();
//Null until the first read
const foundDevices = ref(null);
//The speaker the remove dialog asks about
const pendingDevice = ref(null);
const isRemoveOpen = ref(false);
const { isBusy: isSaving, run: runSave } = useBusyKeys();
const { isBusy: isRemoving, run: runRemove } = useBusyRequest();

const listingKey = computed(function () {
    return 'module-devices:' + props.moduleName;
});

const query = computed(function () {
    return {
        filters: {
            module: props.moduleName
        },
        sort: 'name'
    };
});

const { listing, rows: devices, refresh } = useListing(listingKey, 'devices', query);

//False until the first read of both: the sheet does not say there are none before it knows
const isLoaded = computed(function () {
    return listing.value.total !== null && foundDevices.value !== null;
});

const isEmpty = computed(function () {
    return isLoaded.value && devices.value.length === 0 && foundDevices.value.length === 0;
});

const removeTitle = computed(function () {
    if (pendingDevice.value === null) {
        return '';
    }
    return t('radio.settings.devices.removeTitle', { name: pendingDevice.value.name });
});

onMounted(function () {
    ws.listen(WS_KIND, onDevicesChange);
    readFound();
});

onBeforeUnmount(function () {
    ws.unlisten(WS_KIND, onDevicesChange);
});

function onDevicesChange() {
    refreshAll();
}

async function refreshAll() {
    await refresh();
    await readFound();
}

async function readFound() {
    try {
        foundDevices.value = await findFoundDevices(props.moduleName);
    } catch (error) {
        toasts.showError(error);
    }
}

function connectionText(device) {
    if (device.is_connected) {
        return t('radio.settings.devices.connected');
    }
    return t('radio.settings.devices.disconnected');
}

function saveFound(found) {
    return runSave(found.device_key, async function () {
        await saveFoundDevice(found);
        await refreshAll();
    });
}

function askRemove(device) {
    pendingDevice.value = device;
    isRemoveOpen.value = true;
}

//A failure leaves the dialog open and the toast says why
async function removeDevice() {
    const isDone = await runRemove(async function () {
        await deleteDevice(pendingDevice.value.id);
        await refreshAll();
    });
    if (isDone) {
        isRemoveOpen.value = false;
    }
}
</script>
