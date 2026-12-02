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
  is_demo: boolean;
  offers_count: number;
  min_price: number | null;
  max_discount: number | null;
}
export interface ProductList { items: Product[]; total: number; limit: number; offset: number; prices_are_demonstrative: boolean }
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
  promotion_description?: string | null;
  product_url: string | null;
  is_demo: boolean;
  updated_at: string;
}
export interface HistoryPoint {
  id: number;
  offer_id: number;
  store_name: string;
  price: number;
  old_price: number | null;
  recorded_at: string;
  is_demo?: boolean;
  availability_status?: string | null;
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
  demonstrative: boolean;
  // Сводка главной. Необязательна: в демо-режиме считается на клиенте.
  overview?: CatalogOverview;
}
// KPI главной страницы: считаются на сервере одним запросом GET /api/overview.
export interface TrendPoint { day: string; price: number | null }
export interface AvailabilityBreakdown { in_stock: number; out_of_stock: number; unknown: number }
export interface CatalogOverview {
  products_tracked: number;
  products_with_offers: number;
  stores_with_offers: number;
  offers_total: number;
  offers_in_stock: number;
  discount_offers: number;
  products_with_discount: number;
  best_discount: number | null;
  min_competitor_price: number | null;
  last_collected_at: string | null;
  availability: AvailabilityBreakdown;
  trend_days: number;
  trend: TrendPoint[];
}
// Mirrors the collection schemas in app/schemas.py at the repository root.
export interface CollectionLog {
  id: number;
  store_id: number | null;
  source: string | null;
  started_at: string;
  finished_at: string | null;
  status: string;
  products_found: number;
  products_updated: number;
  errors_count: number;
  error_message: string | null;
  duration_ms: number | null;
  is_demo: boolean;
}
export interface CollectionHistory { items: CollectionLog[]; total: number; limit: number; offset: number }
export interface CollectionSource { source: string; status: 'success' | 'partial' | 'failed' | 'never_run'; last_run: CollectionLog | null }
export interface CollectedOffer { query_article: string | null; product_name: string; article: string; price: number; url: string | null; offer_id: number; product_id: number; created_offer: boolean; match_status: string }
export interface SourceRun {
  is_demo: boolean;
  key: string;
  store: string;
  status: string;
  products_requested: number;
  products_found: number;
  offers_saved: number;
  offers_updated: number;
  not_found: string[];
  errors: string[];
  limitation: string | null;
  log_id: number | null;
  offers: CollectedOffer[];
}
export interface CollectionRun { sources: SourceRun[] }
export interface ReviewMatch {
  id: number;
  product_id: number;
  product_name: string;
  competitor_name: string;
  competitor_article: string;
  store_name: string;
  match_score: number;
  reasons: string[];
}
export interface SchedulerJob { id: string; next_run_at: string | null }
export interface CollectionStatus {
  running: boolean;
  current: { started_at: string; trigger: string; sources: string[] | null } | null;
  scheduler_enabled: boolean;
  parsers_interval_minutes: number;
  jobs: SchedulerJob[];
  last_run: CollectionLog | null;
  catalog_sources: Array<{ key: string; name: string; is_demo: boolean }>;
}
