//The pixel icons of the LCD: 8 rows of 8 bits, a 1 is a lit pixel
export const PIXEL_ICONS = {
    //A quaver: the stem, the flag and the head
    note: ['00000111', '00000101', '00000101', '00000101', '00000101', '01111101', '01111101', '00111000'],
    //The head and shoulders of an artist
    person: ['00111100', '00111100', '00111100', '00011000', '01111110', '11111111', '11111111', '11111111'],
    disc: ['00111100', '01000010', '10000001', '10011001', '10011001', '10000001', '01000010', '00111100'],
    //A price tag pointing left, with its hole
    tag: ['00011111', '00100001', '01000001', '10000101', '01000001', '00100001', '00010001', '00011111'],
    list: ['11011111', '11011111', '00000000', '11011111', '11011111', '00000000', '11011111', '11011111'],
    plus: ['00011000', '00011000', '00011000', '11111111', '11111111', '00011000', '00011000', '00011000'],
    sliders: ['01000100', '01001110', '01001110', '01000100', '11100100', '11100100', '01000100', '01000100'],
    //Three lines of text, the last one short
    lines: ['11111100', '00000000', '11111111', '00000000', '11110000', '00000000', '11111110', '00000000'],
    //A radio: the aerial, the body, its speaker and its dial
    radio: ['00000011', '00000110', '11111110', '10000010', '10110010', '10110010', '10000010', '11111110'],
    //A speaker: the box, its small cone and its big one
    speaker: ['01111110', '01000010', '01011010', '01000010', '01011010', '01011010', '01000010', '01111110'],
    //An hourglass, the sand half through
    hourglass: ['11111111', '01000010', '01111110', '00111100', '00011000', '00100100', '01011010', '11111111']
};

//The path of an icon for a viewBox of 0 0 8 8: one unit square per lit pixel
export function toPixelPath(rows) {
    let path = '';
    for (let y = 0; y < rows.length; y++) {
        for (let x = 0; x < rows[y].length; x++) {
            if (rows[y][x] === '1') {
                path += 'M' + x + ' ' + y + 'h1v1h-1z';
            }
        }
    }
    return path;
}
