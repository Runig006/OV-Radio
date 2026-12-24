import { callApi } from './client.js';

//The account types of the running modules: [{name, module, scopes: ['server', 'user'], fields: [{key, type, multiline, default,
//required}]}]; the fields are the ones of a module setting, plus the type secret
export function listAccountTypes() {
    return callApi('QUERY', '/api/accounts/types', {});
}

//The accounts of a scope, 'user' for the ones of the logged in user and 'server' for the ones of the server (it needs the
//permission to manage users): [{id, name, status: 'connected'|'expired', last_error, renew_at, updated_at}]. The values never
//come back
export function listAccounts(scope) {
    return callApi('QUERY', '/api/accounts/list', { scope: scope });
}

//Connects an account, or replaces the one there is: the server checks the values with the service first, and a 422 leaves the
//old one as it was. Answers the account as the list has it
export function connectAccount(name, scope, values) {
    const body = {
        name: name,
        scope: scope,
        values: values
    };
    return callApi('POST', '/api/accounts/connect', body);
}

//Disconnects the account of a type and a scope
export function disconnectAccount(name, scope) {
    const body = {
        name: name,
        scope: scope
    };
    return callApi('DELETE', '/api/accounts/delete', body);
}
