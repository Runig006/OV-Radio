import { callApi } from './client.js';
import { deleteRows, saveRows } from './crud.js';

//The speakers a module finds now that nobody saved: [{module, device_key, name}]
export function findFoundDevices(moduleName) {
    return callApi('QUERY', '/api/devices/found', { module: moduleName });
}

//Saves a speaker that is found now; the server gives it the name the speaker says
export function saveFoundDevice(found) {
    const item = {
        module: found.module,
        device_key: found.device_key
    };
    return saveRows('devices', [item]);
}

//Forgets a saved speaker with its radio and its volume; it is found again while it is in the network
export function deleteDevice(id) {
    return deleteRows('devices', [id]);
}

//Sets the volume of a speaker, a whole number from 0 to 100
export function saveDeviceVolume(id, volume) {
    const item = {
        id: id,
        volume: volume
    };
    return saveRows('devices', [item]);
}

//Sets the label of a speaker (null or a blank text is none) and its options, the whole object with every key the module
//declares; the options sent replace the saved ones, and one in null is not set
export function saveDeviceSettings(id, label, options) {
    const item = {
        id: id,
        label: label,
        options: options
    };
    return saveRows('devices', [item]);
}

//Puts a speaker in a radio, or in none with null; the server takes it out of the one it was in
export function saveDeviceRadio(id, radioId) {
    const item = {
        id: id,
        radio_id: radioId
    };
    return saveRows('devices', [item]);
}
