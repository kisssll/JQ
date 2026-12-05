// otp-code.js — подтверждение телефона кодом на странице регистрации.
// Подключается только при включённом OTP (см. app/web/pages/register.py).
import { toastNetworkError } from './ui-feedback.js';

export function postRegisterPhone(url, phone, fields = {}, flow = '') {
  return fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(flow ? { 'X-Registration-Flow': flow } : {}),
    },
    body: JSON.stringify({ phone, ...fields }),
  });
}

(function () {
  var requestIdInput = document.getElementById('request_id');
  var verifyRequired = document.getElementById('verifyRequired');
  if (!requestIdInput || !verifyRequired || requestIdInput.form.dataset.registrationFlow) return;
  var phoneInput = document.getElementById('phone');
  var codeGroup = document.getElementById('codeGroup');
  var code = document.getElementById('code');

  phoneInput.addEventListener('input', function () {
    if (!requestIdInput.value) return;
    requestIdInput.value = '';
    delete requestIdInput.dataset.pending;
    verifyRequired.hidden = true;
    if (codeGroup) codeGroup.style.display = 'none';
    if (code) {
      code.value = '';
      code.required = false;
    }
  });

  requestIdInput.form.addEventListener('submit', function (event) {
    var pending = requestIdInput.dataset.pending === 'true';
    if (event.defaultPrevented || (requestIdInput.value && !pending)) return;
    event.preventDefault();
    verifyRequired.textContent = pending
      ? 'Поделитесь контактом в боте и дождитесь подтверждения номера.'
      : 'Сначала подтвердите номер телефона.';
    verifyRequired.hidden = false;
    verifyRequired.focus();
  });

  var btn = document.getElementById('sendCodeBtn');
  if (!btn) return;

  var codeHint = document.getElementById('codeHint');

  function startCooldown(seconds) {
    btn.disabled = true;
    var left = seconds;
    var t = setInterval(function () {
      left -= 1;
      if (left <= 0) {
        clearInterval(t);
        btn.disabled = false;
        btn.textContent = 'Получить код';
      } else {
        btn.textContent = 'Повторно через ' + left + 'с';
      }
    }, 1000);
  }

  btn.addEventListener('click', async function () {
    if (!phoneInput.reportValidity()) return;
    var phone = phoneInput.value;
    btn.disabled = true;
    btn.textContent = 'Отправляем...';
    try {
      var res = await postRegisterPhone(btn.dataset.startUrl, phone);
      var data = await res.json();
      if (res.ok && phone === phoneInput.value) {
        requestIdInput.value = data.request_id;
        delete requestIdInput.dataset.pending;
        verifyRequired.hidden = true;
        codeGroup.style.display = '';
        code.value = '';
        code.required = true;
        code.focus();
        var recipient = data.masked_phone || 'ваш номер';
        var hint = data.delivery_method === 'flash_call'
          ? 'Ответьте на звонок на ' + recipient + ' и введите код, который услышите.'
          : 'Код отправлен на ' + recipient;
        if (data.dev_code) {
          hint += ' (dev-код: ' + data.dev_code + ')';
        }
        codeHint.textContent = hint;
        startCooldown(60);
      } else {
        verifyRequired.textContent = res.ok ? 'Номер изменился. Запросите код ещё раз.'
          : typeof data.detail === 'string' ? data.detail : 'Проверьте номер телефона и запросите код ещё раз.';
        verifyRequired.hidden = false;
        btn.disabled = false;
        btn.textContent = 'Получить код';
      }
    } catch (e) {
      toastNetworkError();
      btn.disabled = false;
      btn.textContent = 'Получить код';
    }
  });
})();
