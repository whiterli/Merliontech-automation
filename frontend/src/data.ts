import { api, demoMode } from './api';
import type { CatalogData, Dashboard, Offer } from './types';

async function demo(): Promise<CatalogData> {
  const data = (await import('./demo-data.json')).default;
  // Учебные витрины всегда помечаются как демонстрационные и не имеют исходных страниц.
  return {
    ...data,
    products: data.products.map(product => ({ ...product, is_demo: true })),
    offers: data.offers.map(offer => ({ ...offer, product_url: null, is_demo: true })),
    history: data.history.map(point => ({ ...point, is_demo: true })),
    demonstrative: true,
  };
}

export async function loadCatalog(signal: AbortSignal): Promise<CatalogData> {
  if (demoMode) return demo();
  const [catalog, stores, overview] = await Promise.all([
    api.products(signal),
    api.stores(signal),
    api.overview(signal),
  ]);
  const items: Dashboard[] = [];
  // Ограничиваем число запросов даже при росте каталога: пачки по 6.
  // KPI и график главной больше не зависят от этого обхода — они приходят
  // из /api/overview. Здесь остаются только предложения для таблиц и карточек.
  for (let offset = 0; offset < catalog.items.length; offset += 6) {
    const group = catalog.items.slice(offset, offset + 6);
    items.push(...await Promise.all(group.map(product => api.dashboard(product.id, signal))));
  }
  return {
    products: catalog.items,
    stores,
    offers: items.flatMap(item => item.offers),
    history: items.flatMap(item => item.history),
    demonstrative: catalog.demonstrative,
    overview,
  };
}

export async function loadProduct(id: number, signal: AbortSignal) {
  if (demoMode) {
    const snapshot = await demo();
    const product = snapshot.products.find(item => item.id === id);
    if (!product) return null;
    const offers = snapshot.offers.filter(item => item.product_id === id);
    return { product, offers, history: filterHistory(snapshot.history, offers) };
  }
  const [product, offers, history] = await Promise.all([api.product(id, signal), api.offers(id, signal), api.history(id, signal)]);
  return { product, offers, history };
}

export const isCompetitor = (offer: Offer) => !/^(ситилинк|citilink)$/i.test(offer.store.name.trim());

export function filterHistory<T extends { offer_id: number }>(history: T[], offers: Offer[]) {
  const ids = new Set(offers.map(offer => offer.id));
  return history.filter(point => ids.has(point.offer_id));
}

const currency = new Intl.NumberFormat('ru-RU', { style: 'currency', currency: 'RUB', maximumFractionDigits: 2, minimumFractionDigits: 0 });
const decimal = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });
const dateTime = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Europe/Moscow' });
const shortDateTime = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Moscow' });
export const money = (value: number | null | undefined) => value == null ? '—' : currency.format(value);
export const number = (value: number) => decimal.format(value);
export const percent = (value: number) => `${number(value)}%`;
export const timestamp = (value: string) => Date.parse(/(?:Z|[+-]\d\d:\d\d)$/i.test(value) ? value : value + 'Z');
export const formatDate = (value: string) => dateTime.format(timestamp(value));
export const formatTick = (value: number) => shortDateTime.format(value);
export const sortedUnique = (values: Array<string | null>) => [...new Set(values.filter((value): value is string => !!value))].sort((a, b) => a.localeCompare(b, 'ru'));
export const cheapest = (offers: Offer[]) => offers.length ? Math.min(...offers.map(offer => offer.current_price)) : null;
