() => {
  const text = (root, selector) => root?.querySelector(selector)?.innerText?.trim() || null;
  const visible = selector => [...document.querySelectorAll(selector)].find(el => el.getClientRects().length);
  const offer = visible('.purchase-actions') || visible('.offer');
  const specs = {};
  for (const row of document.querySelectorAll('.property-row')) {
    const key = text(row, '.property-row__name');
    const value = text(row, '.property-row__value');
    if (key && value) specs[key] = value;
  }
  const panel = document.querySelector('.product-tabs__panel--active');
  const detail = panel && !panel.querySelector('.property-row') ? panel.innerText.trim() : '';
  const battery = detail.match(/(?:емкость|ёмкость) аккумулятора[^.\n]{0,40}?(\d[\d \u00a0]{2,5})\s*мА(?:ч|[·*⋅]ч)/i);
  if (battery) specs['Ёмкость аккумулятора, мАч'] = battery[1].replace(/\s/g, '');
  const buttons = [...(offer?.querySelectorAll('button') || [])];
  const actions = offer?.innerText || '';
  const orderable = buttons.some(el => !el.disabled && el.innerText.trim() === 'В корзину');
  const noStock = /нет в наличии|товар закончился/i.test(actions);
  return {
    url: location.href,
    name: text(document, 'h1.product-name'),
    current: text(offer, '.prices-base'),
    old: text(offer, '.prices-discount'),
    displayed_discount: text(offer, '.prices-percent'),
    availability: noStock ? 'out_of_stock' : (orderable ? 'orderable' : 'unknown'),
    promo: /Войдите\s*—\s*цена станет ниже/i.test(document.body.innerText) ? 'Специальная цена при входе, размер не указан' : null,
    region: document.body.innerText.match(/Ваш город\s+([^?\n]+)\?/)?.[1] || null,
    description: detail ? detail.split(/\s+/).slice(0, 12).join(' ') + '…' : null,
    specs,
    observed_at: new Date().toISOString()
  };
}
