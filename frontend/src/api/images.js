import { callApi } from './client.js';

//The pictures of the rows: artists, albums, songs and playlists. They are read by the URL of their ref (coverUrl in
//stores/library.js); these are the routes that change them

//The file is the picture, in any format the backend reads: it is kept as WebP in the place of the one the row had. 204
export function savePicture(kind, id, file) {
    return callApi('PUT', '/api/images/' + kind + '/' + id, file);
}

//The row is left without picture. 204
export function removePicture(kind, id) {
    return callApi('DELETE', '/api/images/' + kind + '/' + id);
}

//A change of the picture of a form: null leaves it, {file: File} puts that one and {file: null} takes it out
export async function applyPictureChange(kind, id, change) {
    if (change === null) {
        return;
    }
    if (change.file === null) {
        await removePicture(kind, id);
        return;
    }
    await savePicture(kind, id, change.file);
}
