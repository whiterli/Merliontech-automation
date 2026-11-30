// Mirrors the response models in app/schemas.py at the repository root.
export interface Store { id: number; name: string; website: string | null }
export interface Product {
  id: number;
  name: string;
  brand: string | null;
  model: string | null;
  article: string | null;
  category: string | null;
  specifications: Record<string, unknown>;
  offers_count: number;
  min_price: number | null;
  max_discount: number | null;
}
export interface ProductList { items: Product[]; total: number; limit: number; offset: number }
export interface Offer {
  id: number;
  product_id: number;
  store: Store;
  external_article: string;
  current_price: number;
  old_price: number | null;
  discount: number | null;
  availability: boolean | null;
  promotion: string | null;
  updated_at: string;
}
export interface HistoryPoint {
  id: number;
  offer_id: number;
  store_name: string;
  price: number;
  old_price: number | null;
  recorded_at: string;
}
export interface Analytics {
  offers_count: number;
  in_stock_count: number;
  min_price: number | null;
  max_price: number | null;
  avg_price: number | null;
  max_discount: number | null;
  best_offer_id: number | null;
  best_store: string | null;
  price_change: number | null;
}
export interface Dashboard {
  product: Product;
  offers: Offer[];
  history: HistoryPoint[];
  analytics: Analytics;
}
export interface CatalogData {
  products: Product[];
  stores: Store[];
  offers: Offer[];
  history: HistoryPoint[];
}
