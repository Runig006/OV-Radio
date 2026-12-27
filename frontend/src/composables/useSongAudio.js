import { onBeforeUnmount, onMounted, toValue, watch } from 'vue';
import { connectSongGain } from '../songGain.js';

//The audio element of a player, through the gain of its song (songGain.js): connected when the component mounts, and
//silenced and disconnected when it goes, since a removed audio element would go on sounding. gain, when given, is a
//value, a ref or a getter of the dB the song sounds with; null is the file as it is
export function useSongAudio(audio, gain) {
    let sound = null;
    const stateListeners = [];

    onMounted(function () {
        sound = connectSongGain(audio.value);
        sound.setSongGain(gain === undefined ? null : toValue(gain));
        for (const listener of stateListeners) {
            sound.addStateListener(listener);
        }
    });

    if (gain !== undefined) {
        watch(function () {
            return toValue(gain);
        }, function (value) {
            setGain(value);
        });
    }

    onBeforeUnmount(function () {
        audio.value.pause();
        audio.value.removeAttribute('src');
        audio.value.load();
        for (const listener of stateListeners) {
            sound.removeStateListener(listener);
        }
        sound.disconnectSound();
    });

    //Plays it; the browser lets the sound start only after a click, so every play wakes it. The promise fails when the
    //browser refuses
    function play() {
        sound.resumeSound();
        return audio.value.play();
    }

    function setGain(value) {
        if (sound !== null) {
            sound.setSongGain(value);
        }
    }

    //Wakes the sound without playing: a click that unlocks it
    function resumeSound() {
        sound.resumeSound();
    }

    function isSoundRunning() {
        return sound !== null && sound.isSoundRunning();
    }

    //Called when the browser starts or stops the sound; only during the setup of the component
    function onSoundStateChange(listener) {
        stateListeners.push(listener);
    }

    return {
        play,
        setGain,
        resumeSound,
        isSoundRunning,
        onSoundStateChange
    };
}
