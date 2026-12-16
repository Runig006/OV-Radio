import { callApi } from './client.js';

//The rows of the settings table, a stretch at a time: {items: [{id, key, type, options, value, is_set}], next_cursor}
//type is int, select, secret...; options holds min, max and choices. A secret never comes back: its value is null and
//is_set says whether it has one. next_cursor is null at the end
export function scrollSettings(cursor) {
    return callApi('QUERY', '/api/settings/scroll', { cursor: cursor, limit: 500 });
}

//Saves rows: an item with an id updates that row, one with a key and no id creates it; answers the saved rows
//[{id, value}] or [{key, value}]
export function saveSettingRows(items) {
    return callApi('POST', '/api/settings/save', items);
}
