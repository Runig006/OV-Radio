import { callApi } from './client.js';

//All the users, by name: [{id, name, permissions}]
export function getUsers() {
    return callApi('GET', '/api/users');
}

export function getUser(userId) {
    return callApi('GET', '/api/users/' + userId);
}

//data: {name, password, permissions}; the password is required
export function createUser(data) {
    return callApi('POST', '/api/users', data);
}

//data: {name, password, permissions}; an empty password keeps the current one
export function updateUser(userId, data) {
    return callApi('PATCH', '/api/users/' + userId, data);
}

export function deleteUser(userId) {
    return callApi('DELETE', '/api/users/' + userId);
}
