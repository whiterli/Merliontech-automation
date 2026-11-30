import axios from 'axios';
import type { Product, ProductList, Offer, HistoryPoint, Store, Dashboard } from './types';

export const apiUrl = (import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '');
export const demoMode = import.meta.env.VITE_DEMO_MODE === 'true';
export const dataLabel = demoMode
  ? 'Демонстрационный режим · Данные из учебных витрин'
  : import.meta.env.VITE_DATA_LABEL?.trim();
const http = axios.create({ baseURL: apiUrl, timeout: 12000 });
const get = async <T>(path: string, signal: AbortSignal, params?: object) =>
  (await http.get<T>(path, { signal, params })).data;

export const api = {
  async products(signal: AbortSignal) {
    const items: Product[] = [];
    while (true) {
      const page = await get<ProductList>('/api/products', signal, { limit: 200, offset: items.length });
      items.push(...page.items);
      if (!page.items.length || items.length >= page.total) return items;
    }
  },
  product: (id: number, signal: AbortSignal) => get<Product>(`/api/products/${id}`, signal),
  offers: (id: number, signal: AbortSignal) => get<Offer[]>(`/api/products/${id}/offers`, signal),
  history: (id: number, signal: AbortSignal) => get<HistoryPoint[]>(`/api/products/${id}/history`, signal),
  stores: (signal: AbortSignal) => get<Store[]>('/api/stores', signal),
  dashboard: (id: number, signal: AbortSignal) => get<Dashboard>(`/api/dashboard/${id}`, signal),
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
