import { callApi } from './client.js';

export function login(name, password) {
    return callApi('POST', '/api/auth/login', { name: name, password: password });
}

export function logout() {
    return callApi('POST', '/api/auth/logout');
}

export function getMe() {
    return callApi('GET', '/api/auth/me');
}

//data: {name, password, current_password}; the password only with the current one, the permissions never change here
export function updateMe(data) {
    return callApi('PATCH', '/api/auth/me', data);
}
