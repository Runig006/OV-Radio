import { callApi } from './client.js';

//The rows of the settings table, a stretch at a time: {items: [{id, key, value, is_set}], next_after_id}
//A secret never comes back: its value is null and is_set says whether it has one
export function scrollSettings(afterId) {
    return callApi('QUERY', '/api/settings/scroll', { after_id: afterId ?? null, limit: 500 });
}

//Saves rows: an item with an id updates that row, one with a key and no id creates it; answers the saved rows
//[{id, value}] or [{key, value}]
export function saveSettingRows(items) {
    return callApi('POST', '/api/settings/save', items);
}
