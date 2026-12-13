import html2canvas from 'html2canvas';

const page = document.querySelector('[data-external-capture]');

async function captureProfile() {
  const path = page.dataset.externalCapture;
  if (!/^\/external\/[1-9]\d*$/.test(path)) throw new Error('Invalid profile path');
  const response = await fetch(path, {
    credentials: 'same-origin',
    headers: { Accept: 'text/html' },
    redirect: 'error',
    cache: 'no-store',
  });
  if (!response.ok) throw new Error('Profile unavailable');
  const profile = new DOMParser().parseFromString(await response.text(), 'text/html');
  const header = profile.querySelector('.salon-main > .salon-head');
  if (!header) throw new Error('Profile card unavailable');
  const description = profile.querySelector('.salon-main > .salon-block:has(> .salon-about)');
  const target = page.querySelector('[data-capture-card]');
  const nodes = [header, description].filter(Boolean).map(node => document.importNode(node, true));
  for (const node of nodes) {
    // Только штатное фото профиля с того же сайта. Галерея, ссылки и шапка
    // аккаунта в снимок не входят, независимо от сессии оператора.
    for (const image of node.querySelectorAll('img')) {
      if (image.getAttribute('src') !== path + '/photo') {
        image.remove();
      } else {
        image.removeAttribute('srcset');
        image.loading = 'eager';
      }
    }
  }
  target.replaceChildren(...nodes);

  await document.fonts.ready;
  await Promise.all([...target.querySelectorAll('img')].map(img => img.decode().catch(() => img.remove())));
  const color = getComputedStyle(document.body).backgroundColor;
  const surface = getComputedStyle(document.documentElement).getPropertyValue('--color-surface').trim();
  const canvas = await html2canvas(target, {
    allowTaint: false,
    useCORS: false,
    backgroundColor: color === 'rgba(0, 0, 0, 0)' ? (surface || undefined) : color,
    imageTimeout: 5000,
    logging: false,
    scale: 2,
  });
  const image = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  if (!image) throw new Error('PNG unavailable');

  const url = URL.createObjectURL(image);
  window.addEventListener('pagehide', () => URL.revokeObjectURL(url), { once: true });
  const download = page.querySelector('[data-capture-download]');
  download.href = url;
  download.hidden = false;
  page.querySelector('[data-capture-status]').textContent =
    'Снимок готов. Скачайте PNG и прикрепите его в VK вручную.';
}

if (page) {
  captureProfile().catch(() => {
    page.querySelector('[data-capture-status]').textContent =
      'Не удалось подготовить PNG. Откройте анкету и сделайте снимок вручную.';
  });
}
