import { postRegisterPhone } from './otp-code.js';

const VERIFY_URL = '/api/v1/auth/register/verify-web';
const RETRY = 'Не удалось связаться с Руми. Попробуйте ещё раз.';
const EXPIRED = 'Подтверждение истекло. Запросите новое.';
const EXISTING = 'Аккаунт с таким телефоном уже есть. Войдите или восстановите пароль.';
const NAME_LENGTH = 'Суммарная длина фамилии, имени и отчества — до 100 символов.';
const NAME_REQUIRED = 'Укажите фамилию, имя и отчество или отметьте «Нет отчества».';

function init(form) {
  const panels = [...form.querySelectorAll('[data-register-step]')];
  const phone = form.elements.phone;
  const code = form.elements.code;
  const requestId = form.elements.request_id;
  const password = form.elements.password;
  const confirmation = form.elements.password_confirmation;
  const patronymic = form.elements.patronymic;
  const noPatronymic = form.elements.no_patronymic;
  const nameFields = [form.elements.last_name, form.elements.first_name, patronymic];
  const status = form.querySelector('[data-register-status]');
  const cancel = form.querySelector('[data-cancel-verification]');
  const resume = form.querySelector('[data-resume-verification]');
  const next = form.querySelector('[data-register-next]');
  const verifyWithoutCode = form.querySelector('[data-verify-phone]');
  const codeGroup = form.querySelector('#codeGroup');
  const checkCode = form.querySelector('#checkCodeBtn');
  const codeHint = form.querySelector('#codeHint');
  const botLink = form.querySelector('#msgrOpenLink');
  const methods = [...form.querySelectorAll('[data-start-url]')];
  const sms = form.querySelector('#sendCodeBtn');
  const recovery = document.getElementById('registerRecovery');
  const submit = form.querySelector('#submitBtn');
  const flow = form.dataset.registrationFlow;
  const headers = { 'X-Registration-Flow': flow };
  let step = 0;
  let attempt = null;
  let verified = false;
  let starting = false;
  let checking = false;
  let submitting = false;
  let revision = 0;
  let poll;
  let cooldown = 0;
  let writes = Promise.resolve();

  function write(operation) {
    const result = writes.then(operation);
    writes = result.catch(() => {});
    return result;
  }

  function error(message = '', existing = false) {
    const notice = panels[step].querySelector('[data-step-error]');
    notice.textContent = message;
    notice.hidden = !message;
    recovery.hidden = !existing;
  }

  function show(index) {
    error();
    panels[step].hidden = true;
    step = index;
    panels[step].hidden = false;
    const heading = panels[step].querySelector('h2');
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: 'nearest', behavior: 'instant' });
  }

  function updatePhoneControls() {
    methods.forEach(button => { button.disabled = starting || verified || (button === sms && Date.now() < cooldown); });
    if (verifyWithoutCode) verifyWithoutCode.disabled = checking;
    if (checkCode) checkCode.disabled = checking;
    resume.hidden = !verified;
    cancel.hidden = !attempt && !starting;
    if (botLink) botLink.hidden = !attempt?.bot || verified;
    if (codeGroup) codeGroup.style.display = attempt && !attempt.bot && !verified ? '' : 'none';
  }

  function reset({ revoke = false } = {}) {
    const hadAttempt = !!attempt || starting;
    clearTimeout(poll);
    revision += 1;
    attempt = null;
    verified = false;
    starting = false;
    checking = false;
    if (requestId) requestId.value = '';
    if (code) code.value = '';
    status.textContent = '';
    updatePhoneControls();
    if (!revoke || !hadAttempt) return;
    const version = revision;
    write(async () => {
      const response = await fetch(VERIFY_URL, { method: 'DELETE', headers });
      if (!response.ok) throw new Error();
    }).catch(() => {
      if (version === revision && step === 1) error(RETRY);
    });
  }

  function schedulePoll() {
    clearTimeout(poll);
    if (attempt?.bot && !verified) poll = setTimeout(() => verifyPhone(false), 3000);
  }

  async function verifyPhone(manual) {
    if (checking || starting) return;
    if (attempt && Date.now() >= attempt.expires) {
      reset();
      error(EXPIRED);
      return;
    }
    const input = attempt && !attempt.bot && !verified ? code.value.trim() : '';
    if (manual && attempt && !attempt.bot && !verified && !input) {
      error('Введите код подтверждения.');
      code.focus();
      return;
    }
    if (!phone.reportValidity()) return;
    if (manual) error();
    const version = revision;
    checking = true;
    updatePhoneControls();
    try {
      const response = await postRegisterPhone(VERIFY_URL, phone.value, { request_id: attempt?.id || '', code: input }, flow);
      const data = await response.json();
      if (version !== revision) return;
      if (!response.ok) {
        if (manual || response.status === 403) error(typeof data.detail === 'string' ? data.detail : RETRY);
        if (response.status === 403) reset();
      } else if (data.status === 'confirmed') {
        verified = true;
        clearTimeout(poll);
        if (code) code.value = '';
        status.textContent = 'Телефон подтверждён.';
        if (step === 1) show(2);
      } else if (data.status === 'expired') {
        reset();
        error(EXPIRED);
      } else if (data.status === 'wrong_code') {
        error('Код не подошёл. Проверьте его и попробуйте ещё раз.');
        code?.focus();
      }
    } catch {
      if (manual && version === revision) error(RETRY);
    } finally {
      if (version === revision) {
        checking = false;
        updatePhoneControls();
        schedulePoll();
      }
    }
  }

  async function start(button) {
    if (starting || !phone.reportValidity()) return;
    reset({ revoke: true });
    error();
    const bot = button.dataset.channel;
    const tab = bot ? window.open('about:blank', '_blank') : null;
    if (tab) tab.opener = null;
    const version = revision;
    const number = phone.value;
    starting = true;
    updatePhoneControls();
    status.textContent = bot ? `Готовим переход в ${bot}…` : 'Запрашиваем код…';
    try {
      const response = await write(() => postRegisterPhone(button.dataset.startUrl, number, {}, flow));
      const data = await response.json();
      if (version !== revision) { tab?.close(); return; }
      status.textContent = '';
      if (!response.ok) {
        tab?.close();
        error(response.status === 409 ? EXISTING : typeof data.detail === 'string' ? data.detail : 'Проверьте номер телефона.', response.status === 409);
        return;
      }
      attempt = { id: data.request_id, bot, expires: Date.now() + data.expires_in_seconds * 1000 };
      requestId.value = attempt.id;
      if (bot) {
        botLink.href = data.deep_link;
        botLink.textContent = `Открыть ${bot}`;
        if (tab && !tab.closed) tab.location.replace(data.deep_link);
        status.textContent = 'В боте нажмите «Поделиться контактом» и вернитесь в эту вкладку.';
        schedulePoll();
      } else {
        cooldown = Date.now() + 60000;
        setTimeout(updatePhoneControls, 60000);
        const recipient = data.masked_phone || 'ваш номер';
        codeHint.textContent = data.delivery_method === 'flash_call'
          ? `Ответьте на звонок на ${recipient} и введите код, который услышите.`
          : `Код отправлен на ${recipient}.`;
        if (data.dev_code) codeHint.textContent += ` Тестовый код ${data.dev_code}.`;
      }
    } catch {
      tab?.close();
      if (version === revision) error(RETRY);
    } finally {
      if (version === revision) {
        starting = false;
        updatePhoneControls();
        if (attempt && !bot && step === 1) code.focus();
      }
    }
  }

  function showPhone() {
    if (nameFields.some(input => !input.reportValidity())) return;
    const parts = nameFields.filter(input => !input.disabled).map(input => input.value.trim());
    if (noPatronymic && parts.some(part => !part)) { error(NAME_REQUIRED); return; }
    if (parts.filter(Boolean).join(' ').length > 100) { error(NAME_LENGTH); return; }
    show(1);
  }

  next.addEventListener('click', showPhone);
  form.querySelectorAll('[data-register-back]').forEach(button => {
    button.addEventListener('click', () => { if (!submitting) show(step - 1); });
  });
  if (noPatronymic) {
    const change = () => {
      patronymic.disabled = noPatronymic.checked;
      patronymic.required = !noPatronymic.checked;
    };
    noPatronymic.addEventListener('change', change);
    change();
  }
  phone.addEventListener('input', () => {
    if (attempt || starting || verified || checking) {
      reset({ revoke: true });
      status.textContent = 'Номер изменился. Подтвердите новый номер.';
    }
    error();
  });
  cancel.addEventListener('click', () => {
    reset({ revoke: true });
    status.textContent = 'Подтверждение отменено. Выберите способ ещё раз.';
    phone.focus();
  });
  methods.forEach(button => button.addEventListener('click', () => start(button)));
  [resume, checkCode, verifyWithoutCode].filter(Boolean).forEach(button => button.addEventListener('click', () => verifyPhone(true)));
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && attempt?.bot && !verified) verifyPhone(false);
  });
  form.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.isComposing || step === 2 || !event.target.matches('input:not([type="checkbox"])')) return;
    event.preventDefault();
    if (step === 0) showPhone();
    if (step === 1 && (attempt && !attempt.bot || verified || verifyWithoutCode)) verifyPhone(true);
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (step !== 2 || !verified || submitting) return;
    error();
    if (!password.reportValidity() || !confirmation.reportValidity()) return;
    if (password.value !== confirmation.value) {
      error('Пароли не совпадают. Введите одинаковый пароль в обоих полях.');
      confirmation.focus();
      return;
    }
    if (!form.elements.pd_consent.checked) { error('Отметьте согласие на обработку персональных данных.'); return; }
    submitting = true;
    submit.disabled = true;
    submit.textContent = 'Создаём аккаунт…';
    try {
      const response = await fetch(form.action, { method: 'POST', headers, body: new FormData(form) });
      const data = await response.json();
      if (response.ok && data.redirect) { location.assign(data.redirect); return; }
      if (['bad_code', 'no_code', 'bad_phone', 'phone_exists'].includes(data.error)) {
        reset({ revoke: true });
        show(1);
        error(data.error === 'phone_exists' ? EXISTING : EXPIRED, data.error === 'phone_exists');
      } else if (data.error === 'bad_full_name') {
        show(0);
        error(noPatronymic ? NAME_REQUIRED + ' Всего до 100 символов.' : NAME_LENGTH);
      } else {
        error({
          weak_password: 'Выберите другой пароль. Нужны не менее 8 символов, большая и маленькая буквы и цифра.',
          password_mismatch: 'Пароли не совпадают.',
          no_consent: 'Отметьте согласие на обработку персональных данных.',
        }[data.error] || (typeof data.detail === 'string' ? data.detail : RETRY));
      }
    } catch {
      error(RETRY);
    } finally {
      submitting = false;
      submit.disabled = false;
      submit.textContent = 'Создать аккаунт';
    }
  });
}

const form = document.querySelector('form[data-registration-flow]');
if (form) init(form);
