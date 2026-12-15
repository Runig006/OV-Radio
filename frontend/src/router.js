import { createRouter, createWebHashHistory } from 'vue-router';
import { useAuthStore } from './stores/auth.js';
import AddView from './views/AddView.vue';
import JobsView from './views/JobsView.vue';
import LibraryGroupView from './views/LibraryGroupView.vue';
import LibraryMaintenanceView from './views/LibraryMaintenanceView.vue';
import LibraryView from './views/LibraryView.vue';
import LoginView from './views/LoginView.vue';
import LogsView from './views/LogsView.vue';
import PlaylistEditView from './views/PlaylistEditView.vue';
import PlaylistsView from './views/PlaylistsView.vue';
import PlaylistView from './views/PlaylistView.vue';
import ProfileView from './views/ProfileView.vue';
import SettingsView from './views/SettingsView.vue';
import UserEditView from './views/UserEditView.vue';
import UsersView from './views/UsersView.vue';

//The library pages, one route each; the old ?view= of the front page went to these
const LIBRARY_VIEWS = ['songs', 'artists', 'albums', 'genres'];

//Hash history: the API will serve the built app as static files and needs no fallback route for deep links
//meta.permission: only for a user who has it, the others go to the library
//meta.section: the section of the LCD header the page belongs to, so its subviews light the same one
const ROUTES = [
    {
        path: '/login',
        name: 'login',
        component: LoginView,
        meta: {
            isPublic: true
        }
    },
    {
        path: '/',
        redirect: redirectLibrary
    },
    {
        path: '/library/songs',
        name: 'library-songs',
        component: LibraryView,
        props: {
            mode: 'songs'
        },
        meta: {
            section: 'songs'
        }
    },
    {
        path: '/library/artists',
        name: 'library-artists',
        component: LibraryView,
        props: {
            mode: 'artists'
        },
        meta: {
            section: 'artists'
        }
    },
    {
        path: '/library/albums',
        name: 'library-albums',
        component: LibraryView,
        props: {
            mode: 'albums'
        },
        meta: {
            section: 'albums'
        }
    },
    {
        path: '/library/genres',
        name: 'library-genres',
        component: LibraryView,
        props: {
            mode: 'genres'
        },
        meta: {
            section: 'genres'
        }
    },
    //The groups: one artist, album or genre with its songs; groupKind says which view it is
    {
        path: '/library/artists/:id(\\d+)',
        name: 'library-artist',
        component: LibraryGroupView,
        props: getGroupProps,
        meta: {
            groupKind: 'artists',
            section: 'artists'
        }
    },
    {
        path: '/library/albums/:id(\\d+)',
        name: 'library-album',
        component: LibraryGroupView,
        props: getGroupProps,
        meta: {
            groupKind: 'albums',
            section: 'albums'
        }
    },
    {
        path: '/library/genres/:id(\\d+)',
        name: 'library-genre',
        component: LibraryGroupView,
        props: getGroupProps,
        meta: {
            groupKind: 'genres',
            section: 'genres'
        }
    },
    {
        path: '/playlists',
        name: 'playlists',
        component: PlaylistsView,
        meta: {
            section: 'playlists'
        }
    },
    {
        path: '/playlists/new',
        name: 'playlist-new',
        component: PlaylistEditView,
        meta: {
            section: 'playlists'
        }
    },
    {
        path: '/playlists/:id(\\d+)',
        name: 'playlist',
        component: PlaylistView,
        props: getIdProps,
        meta: {
            section: 'playlists'
        }
    },
    {
        path: '/playlists/:id(\\d+)/edit',
        name: 'playlist-edit',
        component: PlaylistEditView,
        props: getIdProps,
        meta: {
            section: 'playlists'
        }
    },
    {
        path: '/add',
        name: 'add',
        component: AddView,
        meta: {
            section: 'add',
            permission: 'downloads.manage'
        }
    },
    {
        path: '/profile',
        name: 'profile',
        component: ProfileView
    },
    {
        path: '/settings',
        name: 'settings',
        component: SettingsView,
        meta: {
            section: 'settings'
        },
        children: [
            {
                path: 'users',
                name: 'users',
                component: UsersView,
                meta: {
                    permission: 'users.manage'
                }
            },
            {
                path: 'users/new',
                name: 'user-new',
                component: UserEditView,
                meta: {
                    permission: 'users.manage'
                }
            },
            {
                path: 'users/:id(\\d+)/edit',
                name: 'user-edit',
                component: UserEditView,
                props: getIdProps,
                meta: {
                    permission: 'users.manage'
                }
            },
            //What the server is doing: the pipeline stages and their failed songs
            {
                path: 'jobs',
                name: 'jobs',
                component: JobsView,
                meta: {
                    permission: 'downloads.manage'
                }
            },
            //The cleanup of the library: what has no song is no longer deleted on its own
            {
                path: 'library',
                name: 'library-maintenance',
                component: LibraryMaintenanceView,
                meta: {
                    permission: 'library.manage'
                }
            },
            //The logs need no permission beyond the login, as they did at the top
            {
                path: 'logs',
                name: 'logs',
                component: LogsView
            }
        ]
    },
    //The users used to live at the top: the old paths go to the same pages under settings
    {
        path: '/users',
        redirect: {
            name: 'users'
        }
    },
    {
        path: '/users/new',
        redirect: {
            name: 'user-new'
        }
    },
    {
        path: '/users/:id(\\d+)/edit',
        redirect: redirectUserEdit
    },
    //The logs used to be a section of their own: the old path goes to the page under settings
    {
        path: '/logs',
        redirect: {
            name: 'logs'
        }
    }
];

export const router = createRouter({
    history: createWebHashHistory(),
    routes: ROUTES
});

router.beforeEach(checkSession);

function getIdProps(route) {
    return {
        id: Number(route.params.id)
    };
}

//The group pages take the kind from their route and the id from the path
function getGroupProps(route) {
    return {
        kind: route.meta.groupKind,
        groupId: Number(route.params.id)
    };
}

//An old user edit path goes to the same user under settings
function redirectUserEdit(route) {
    return {
        name: 'user-edit',
        params: {
            id: route.params.id
        }
    };
}

//The front page used to be the library with ?view=: each old view goes to its own page, the songs without one
function redirectLibrary(route) {
    const view = LIBRARY_VIEWS.includes(route.query.view) ? route.query.view : 'songs';
    return {
        name: 'library-' + view
    };
}

async function checkSession(to) {
    const auth = useAuthStore();
    if (!auth.isChecked) {
        await auth.loadUser();
    }
    if (to.meta.isPublic) {
        if (auth.user !== null && to.name === 'login') {
            return {
                name: 'library-songs'
            };
        }
        return true;
    }
    if (auth.user === null) {
        return {
            name: 'login'
        };
    }
    if (to.meta.permission !== undefined && !auth.can(to.meta.permission)) {
        return {
            name: 'library-songs'
        };
    }
    return true;
}
