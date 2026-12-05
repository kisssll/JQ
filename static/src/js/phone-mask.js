import { formatInput, nationalDigits } from './ru-phone.js';

function telephone(target) {
    return target instanceof HTMLInputElement && target.type === 'tel' && !target.readOnly;
}

function prepare(input) {
    input.placeholder = '+7 (___) ___-__-__';
    input.autocomplete ||= 'tel';
    // Pasted numbers may contain spaces and punctuation.
    if (input.maxLength > 0 && input.maxLength < 32) input.maxLength = 32;
    if (input.value === '+7') input.value = '';
}

function validate(input) {
    input.setCustomValidity(input.value && nationalDigits(input.value).length !== 10
        ? 'Введите 10 цифр номера после +7.' : '');
}

document.querySelectorAll('input[type="tel"]').forEach(input => {
    if (telephone(input)) prepare(input);
});
document.addEventListener('focusin', event => {
    if (telephone(event.target)) prepare(event.target);
});
document.addEventListener('input', event => {
    if (!telephone(event.target)) return;
    formatInput(event.target);
    validate(event.target);
}, true);
