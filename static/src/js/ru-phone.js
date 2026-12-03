// Accept a national number or a full number with the Russian country/trunk prefix.
export function nationalDigits(value) {
    const digits = value.replace(/\D/g, '');
    const national = value.trimStart().startsWith('+7') ? digits.slice(1) : digits;
    if (national.length === 11 && /^[78]/.test(national)) {
        return national.slice(1);
    }
    return national;
}

export function displayPhone(value) {
    const n = nationalDigits(value);
    if (!n) return '';
    let result = '+7 (' + n.slice(0, 3);
    if (n.length > 3) result += ') ' + n.slice(3, 6);
    if (n.length > 6) result += '-' + n.slice(6, 8);
    if (n.length > 8) result += '-' + n.slice(8);
    return result;
}

// Keep the caret after the same national digit when separators move.
export function formatInput(input) {
    const raw = input.value;
    const formatted = displayPhone(raw);
    if (formatted === raw) return;
    const suffixDigits = raw.slice(input.selectionStart ?? raw.length).replace(/\D/g, '').length;
    input.value = formatted;
    let pos = formatted.length;
    for (let left = suffixDigits; pos > 0 && left > 0; pos--) {
        if (/\d/.test(formatted[pos - 1])) left--;
    }
    input.setSelectionRange(pos, pos);
}
