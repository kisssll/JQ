// verify-messenger.js — подтверждение телефона через бота Telegram ИЛИ MAX.
// Одна механика на оба канала: кнопка → POST <data-start-url> → deep link →
// поллинг /tg-status до confirmed → ✓ (вторая кнопка гаснет — канал не важен).
import { toastNetworkError } from './ui-feedback.js';

(function () {
  var buttons = Array.from(document.querySelectorAll('.msgr-verify-btn'));
  if (!buttons.length) return;

  var hint = document.getElementById('msgrHint');
  var openLink = document.getElementById('msgrOpenLink');
  var verifyRequired = document.getElementById('verifyRequired');
  var requestIdInput = document.getElementById('request_id');
  var phoneInput = document.getElementById('phone');
  var pollTimer = null;
  var messengerRequestId = null;
  var deadline = 0;

  function setHint(text) { if (hint) hint.textContent = text; }

  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  function resetButtons() {
    if (openLink) openLink.hidden = true;
    buttons.forEach(function (b) {
      b.disabled = false;
      b.textContent = b.dataset.label;
    });
  }

  phoneInput.addEventListener('input', function () {
    if (!messengerRequestId) return;
    stopPolling();
    messengerRequestId = null;
    resetButtons();
    setHint('Номер изменился. Подтвердите новый номер.');
  });

  function markConfirmed() {
    stopPolling();
    delete requestIdInput.dataset.pending;
    if (verifyRequired) verifyRequired.hidden = true;
    if (openLink) openLink.hidden = true;
    buttons.forEach(function (b) {
      b.disabled = true;
      b.textContent = 'Номер подтверждён ✓';
    });
    setHint('Номер подтверждён. Придумайте пароль и нажмите «Создать аккаунт».');
  }

  async function poll() {
    if (messengerRequestId !== requestIdInput.value) {
      stopPolling();
      resetButtons();
      setHint('Введите полученный код или снова выберите мессенджер.');
      return;
    }
    if (Date.now() > deadline) {
      stopPolling();
      requestIdInput.value = '';
      delete requestIdInput.dataset.pending;
      resetButtons();
      setHint('Время подтверждения вышло — нажмите кнопку ещё раз.');
      return;
    }
    try {
      var polledId = messengerRequestId;
      var res = await fetch(
        '/api/v1/auth/register/tg-status?request_id=' +
          encodeURIComponent(polledId)
      );
      if (!res.ok) return; // транзиентная ошибка/лимит — следующий тик
      var data = await res.json();
      if (polledId !== messengerRequestId || polledId !== requestIdInput.value) return;
      if (data.status === 'confirmed') markConfirmed();
      if (data.status === 'not_found') {
        stopPolling();
        requestIdInput.value = '';
        delete requestIdInput.dataset.pending;
        resetButtons();
        setHint('Подтверждение устарело — нажмите кнопку ещё раз.');
      }
    } catch (e) { /* сеть моргнула — ждём следующий тик */ }
  }

  buttons.forEach(function (btn) {
    btn.dataset.label = btn.textContent;
    btn.addEventListener('click', async function () {
      if (!phoneInput.reportValidity()) return;
      var phone = phoneInput.value;
      // Открываем вкладку прямо по клику, пока браузер разрешает это.
      var botTab = window.open('about:blank', '_blank');
      if (botTab) botTab.opener = null;
      buttons.forEach(function (b) { b.disabled = true; });
      btn.textContent = 'Открываем ' + btn.dataset.channel + '…';
      try {
        var res = await fetch(btn.dataset.startUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ phone: phone })
        });
        var data = await res.json();
        if (!res.ok) {
          if (botTab) botTab.close();
          setHint(typeof data.detail === 'string' ? data.detail : 'Проверьте номер телефона и попробуйте ещё раз.');
          resetButtons();
          return;
        }
        if (phone !== phoneInput.value) {
          if (botTab) botTab.close();
          setHint('Номер изменился. Нажмите кнопку ещё раз.');
          resetButtons();
          return;
        }
        requestIdInput.value = data.request_id;
        requestIdInput.dataset.pending = 'true';
        messengerRequestId = data.request_id;
        if (verifyRequired) verifyRequired.hidden = true;
        var codeGroup = document.getElementById('codeGroup');
        if (codeGroup) codeGroup.style.display = 'none';
        var code = document.getElementById('code');
        if (code) {
          code.value = '';
          code.required = false;
        }
        deadline = Date.now() + (data.expires_in_seconds || 600) * 1000;
        if (openLink) {
          openLink.href = data.deep_link;
          openLink.textContent = 'Открыть ' + btn.dataset.channel;
          openLink.hidden = false;
        }
        if (botTab && !botTab.closed) botTab.location.replace(data.deep_link);
        btn.textContent = 'Ждём подтверждения…';
        setHint('Если бот просит, нажмите «Запустить». Затем нажмите «Поделиться контактом» и вернитесь сюда.');
        stopPolling();
        pollTimer = setInterval(poll, 2500);
      } catch (e) {
        if (botTab) botTab.close();
        toastNetworkError();
        setHint('Не удалось открыть бот. Попробуйте ещё раз.');
        resetButtons();
      }
    });
  });
})();
