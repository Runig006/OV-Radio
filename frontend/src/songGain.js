//20 dB are ten times the amplitude
const DECIBELS_PER_DECADE = 20;

//One for the whole app: a browser only allows a few
let audioContext = null;

function getAudioContext() {
    if (audioContext === null) {
        audioContext = new AudioContext();
    }
    return audioContext;
}

//The dB of a gain as the factor the sound is multiplied by; a song without a gain sounds as its file is
export function convertGainToFactor(gain) {
    if (gain === null) {
        return 1;
    }
    return 10 ** (Number(gain) / DECIBELS_PER_DECADE);
}

//Takes the sound of an audio element through Web Audio, since its volume cannot go over 1 and a quiet song needs more.
//The element sounds only while the context runs, and a browser starts it after a click: resumeSound goes with every
//play
export function connectSongGain(element) {
    const context = getAudioContext();
    const source = context.createMediaElementSource(element);
    const gainNode = context.createGain();
    source.connect(gainNode);
    gainNode.connect(context.destination);

    function setSongGain(gain) {
        gainNode.gain.value = convertGainToFactor(gain);
    }

    function resumeSound() {
        context.resume();
    }

    function isSoundRunning() {
        return context.state === 'running';
    }

    //The listener is called when the context starts or stops
    function addStateListener(listener) {
        context.addEventListener('statechange', listener);
    }

    function removeStateListener(listener) {
        context.removeEventListener('statechange', listener);
    }

    function disconnectSound() {
        source.disconnect();
        gainNode.disconnect();
    }

    return {
        setSongGain,
        resumeSound,
        isSoundRunning,
        addStateListener,
        removeStateListener,
        disconnectSound
    };
}
