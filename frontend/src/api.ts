import axios from 'axios';
import type { Product, ProductList, Offer, HistoryPoint, Store, CollectionHistory, CollectionRun, CollectionSource, CollectionStatus, CatalogOverview, ReviewMatch } from './types';

export const apiUrl = (import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '');
// Демонстрационный режим включается только явным VITE_DEMO_MODE=true.
// При любой ошибке API реальные данные НЕ подменяются демонстрационными.
export const demoMode = import.meta.env.VITE_DEMO_MODE === 'true';
export const dataLabel = demoMode
  ? 'Демонстрационный режим · Данные из учебных витрин'
  : import.meta.env.VITE_DATA_LABEL?.trim();
const http = axios.create({ baseURL: apiUrl, timeout: 12000 });
const get = async <T>(path: string, signal: AbortSignal, params?: object) =>
  (await http.get<T>(path, { signal, params })).data;

export const api = {
  async products(signal: AbortSignal): Promise<{ items: Product[]; demonstrative: boolean }> {
    const items: Product[] = [];
    let demonstrative = false;
    while (true) {
      const page = await get<ProductList>('/api/products', signal, { limit: 200, offset: items.length });
      demonstrative = page.prices_are_demonstrative;
      items.push(...page.items);
      if (!page.items.length || items.length >= page.total) return { items, demonstrative };
    }
  },
  product: (id: number, signal: AbortSignal) => get<Product>(`/api/products/${id}`, signal),
  offers: (id: number, signal: AbortSignal) => get<Offer[]>(`/api/products/${id}/offers`, signal),
  history: (id: number, signal: AbortSignal) => get<HistoryPoint[]>(`/api/products/${id}/history`, signal),
  stores: (signal: AbortSignal) => get<Store[]>('/api/stores', signal),
  // Один запрос вместо обхода dashboard по каждому товару.
  overview: (signal: AbortSignal, days = 30) => get<CatalogOverview>('/api/overview', signal, { days }),
  marketFeed: (signal: AbortSignal) => get<{ offers: Offer[]; history: HistoryPoint[] }>('/api/market-feed', signal),
  collectionSources: (signal: AbortSignal) => get<CollectionSource[]>('/api/collection/sources', signal),
  collectionStatus: (signal: AbortSignal) => get<CollectionStatus>('/api/collection/status', signal),
  collectionHistory: (signal: AbortSignal, limit = 50) => get<CollectionHistory>('/api/collection/history', signal, { limit }),
  pendingMatches: (signal: AbortSignal) => get<ReviewMatch[]>('/api/product-matches', signal, { status: 'pending' }),
  async resolveMatch(id: number, decision: 'confirm' | 'reject') {
    await http.post(`/api/product-matches/${id}/${decision}`);
  },
  // Ручной запуск сбора: парсеры ходят на живые витрины, поэтому таймаут больше.
  async runCollection(sources?: string) {
    return (await http.post<CollectionRun>('/api/collection/run', null, { params: { sources }, timeout: 600000 })).data;
  },
};

export function errorText(error: unknown) {
  if (axios.isAxiosError(error)) {
    if (error.code === 'ECONNABORTED') return 'Сервер не ответил вовремя.';
    if (!error.response) return 'Проверьте, что FastAPI запущен и адрес VITE_API_URL указан верно.';
    const detail = error.response.data?.detail;
    return `HTTP ${error.response.status}${typeof detail === 'string' ? ` · ${detail}` : ''}`;
  }
  return 'Не удалось прочитать данные.';
}
