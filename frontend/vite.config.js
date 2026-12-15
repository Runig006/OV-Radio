import { fileURLToPath, URL } from 'node:url';
import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

//While developing, uvicorn serves the API on this port and Vite the app
const API_URL = 'http://localhost:8000';

export default defineConfig({
    plugins: [vue()],
    css: {
        preprocessorOptions: {
            scss: {
                //The base SCSS taken from DMSc still uses @import
                silenceDeprecations: ['import', 'global-builtin', 'color-functions', 'color-opacity', 'if-function']
            }
        }
    },
    resolve: {
        alias: [
            { find: '@', replacement: fileURLToPath(new URL('./src', import.meta.url)) }
        ]
    },
    server: {
        proxy: {
            //ws: the events socket at /api/events goes through the same proxy
            '/api': { target: API_URL, ws: true },
            //The covers and pictures, served by the API as static files
            '/media': { target: API_URL }
        }
    }
});
