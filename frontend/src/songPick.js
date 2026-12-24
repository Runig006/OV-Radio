import { computed, onBeforeUnmount } from 'vue';
import { useSongSelectionStore } from './stores/songSelection.js';

//A touch held this long without moving this much starts the selection
const LONG_PRESS_MS = 500;
const MOVE_LIMIT = 10;

//How a song of a list is picked: Ctrl or Cmd picks it, Alt or Shift picks the range up to it, a touch held picks it. What a
//plain click does is of the one that draws the song (it opens its window, it plays it). getSong and getListing give the
//song and the listing of stores/listings.js it is in; a null listing is a song that cannot be picked
export function useSongPick(getSong, getListing) {
    const selection = useSongSelectionStore();
    //The long press of a touch: its timer, where the finger went down, and whether it already picked the song
    let pressTimer = null;
    let pressStart = null;
    let pressFired = false;

    const isSelectable = computed(function () {
        return getListing() !== null;
    });

    const isSelected = computed(function () {
        return isSelectable.value && selection.has(getSong().id);
    });

    //While any song is picked, every pickable one shows its checkbox
    const isPicking = computed(function () {
        return isSelectable.value && selection.isActive;
    });

    onBeforeUnmount(endPress);

    //A plain click does plainAction, picked songs or not; with Ctrl or Cmd it picks the song; Alt or Shift picks every song
    //from the last one picked one by one up to this one. A song without a list always does plainAction
    function onClick(event, plainAction) {
        //The click that follows a long press is the press's: it neither does its action nor toggles again
        if (pressFired) {
            pressFired = false;
            return;
        }
        if (!isSelectable.value) {
            plainAction();
            return;
        }
        if (event.altKey || event.shiftKey) {
            selection.selectRange(getSong().id, getListing());
            return;
        }
        if (event.ctrlKey || event.metaKey) {
            selection.toggle(getSong().id, getListing());
            return;
        }
        plainAction();
    }

    //The checkbox picks its song; with Alt or Shift, every song from the last one picked one by one up to this one
    function toggleSelect(event) {
        if (event.altKey || event.shiftKey) {
            selection.selectRange(getSong().id, getListing());
            return;
        }
        selection.toggle(getSong().id, getListing());
    }

    //A touch held still starts the selection with its song; the browser keeps scrolling when the finger moves
    function onPointerDown(event) {
        pressFired = false;
        endPress();
        if (!isSelectable.value || event.pointerType !== 'touch') {
            return;
        }
        pressStart = {
            x: event.clientX,
            y: event.clientY
        };
        pressTimer = setTimeout(function () {
            pressTimer = null;
            pressFired = true;
            selection.toggle(getSong().id, getListing());
        }, LONG_PRESS_MS);
    }

    //Moved too far: it is a scroll, not a long press
    function onPointerMove(event) {
        if (pressStart === null) {
            return;
        }
        const distance = Math.hypot(event.clientX - pressStart.x, event.clientY - pressStart.y);
        if (distance >= MOVE_LIMIT) {
            endPress();
        }
    }

    //The finger is up, cancelled by the browser, or the song goes away
    function endPress() {
        clearTimeout(pressTimer);
        pressTimer = null;
        pressStart = null;
    }

    //The menu of the phone does not open for the long press that picked the song
    function onContextMenu(event) {
        if (pressFired) {
            event.preventDefault();
        }
    }

    return {
        isSelectable,
        isSelected,
        isPicking,
        onClick,
        toggleSelect,
        onPointerDown,
        onPointerMove,
        endPress,
        onContextMenu
    };
}
