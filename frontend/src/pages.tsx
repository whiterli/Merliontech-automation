import { lazy, Suspense, useCallback, useState, type ReactNode } from 'react';
import { ArrowLeft, ArrowRight, BarChart3, Boxes, ExternalLink, Package, PackageMinus, Search, Store as StoreIcon, Tag } from 'lucide-react';
import type { CatalogData, Offer, Product } from './types';
import { api, apiUrl, demoMode } from './api';
import { cheapest, comparisonOffers, filterHistory, formatDate, isCompetitor, loadProduct, money, percent, sortedUnique, timestamp } from './data';
import { Changes, Empty, OffersTable, Panel, Pending, Problem, ProductSelect, Select, StatusPill } from './ui';
import { useData } from './useData';

const DashboardCharts = lazy(() => import('./charts').then(module => ({ default: module.DashboardCharts })));
const PriceHistory = lazy(() => import('./charts').then(module => ({ default: module.PriceHistory })));

export function Title({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return <div className="page-head"><div><h1>{title}</h1>{description && <p>{description}</p>}</div>{action}</div>;
}

function CollectionSummary() {
  const request = useCallback(
    (signal: AbortSignal) => demoMode ? Promise.resolve([]) : api.collectionSources(signal), []);
  const result = useData(request, 'collection-sources');
  if (demoMode) return null;
  const latest = result.status === 'success'
    ? result.data.reduce<string | undefined>((value, item) => item.last_run && (!value || timestamp(item.last_run.started_at) > timestamp(value)) ? item.last_run.started_at : value, undefined)
    : undefined;
  return <Panel title="Последний сбор данных" description={latest ? `Завершён ${formatDate(latest)} МСК` : 'Запусков пока не было'}
    action={<a className="button secondary" href="#/collection">Подробнее <ArrowRight size={16} /></a>}>
    {result.status === 'loading' ? <Pending /> :
      result.status === 'error' ? <Empty title="Статус сбора недоступен" detail={result.error} /> :
        !result.data.length ? <Empty title="Источники не настроены" /> :
          <ul className="source-status-list">{result.data.map(item => <li key={item.source}>
            <strong>{item.source}</strong><StatusPill status={item.status} />
            <span>{item.last_run ? `Найдено товаров: ${item.last_run.products_found} · ошибок: ${item.last_run.errors_count}` : 'Сбор ещё не запускался'}</span>
          </li>)}</ul>}
  </Panel>;
}

export function Overview({ data }: { data: CatalogData }) {
  // KPI приходят из GET /api/overview одним запросом. В демо-режиме сводки нет,
  // поэтому значения считаются на клиенте по тем же правилам.
  const ov = data.overview;
  const competitors = data.offers.filter(offer => isCompetitor(offer));
  const live = competitors.filter(offer => !offer.is_demo);
  const ranking = live.length ? live : competitors;
  const fallbackDiscounts = ranking.filter(offer => (offer.discount ?? 0) > 0);
  const fallbackMin = cheapest(comparisonOffers(competitors));
  const fallbackBest = fallbackDiscounts.length ? Math.max(...fallbackDiscounts.map(offer => offer.discount ?? 0)) : null;

  const tracked = ov?.products_tracked ?? data.products.length;
  const offersTotal = ov?.offers_total ?? data.offers.length;
  const storesCount = ov?.stores_with_offers ?? new Set(data.offers.map(offer => offer.store.id)).size;
  const inStock = ov?.offers_in_stock ?? data.offers.filter(offer => offer.availability === true).length;
  const minPrice = ov ? ov.min_competitor_price : fallbackMin;
  const discountCount = ov?.discount_offers ?? fallbackDiscounts.length;
  const productsWithDiscount = ov?.products_with_discount ?? new Set(fallbackDiscounts.map(offer => offer.product_id)).size;
  const bestDiscount = ov ? ov.best_discount : fallbackBest;

  const cards = [
    { label: 'Товары под наблюдением', value: String(tracked), icon: Package, tone: 'blue', context: `${sortedUnique(data.products.map(product => product.category)).length} категорий` },
    { label: 'Предложения магазинов', value: String(offersTotal), icon: Boxes, tone: 'violet', context: `${storesCount} магазинов · ${inStock} в наличии` },
    { label: 'Минимальная цена конкурента', value: money(minPrice), icon: Tag, tone: 'mint', context: minPrice == null ? 'Предложений конкурентов пока нет' : 'Лучшая цена среди конкурентов' },
    { label: 'Обнаруженные скидки', value: String(discountCount), icon: PackageMinus, tone: 'peach', context: bestDiscount == null ? 'Скидок не найдено' : `У ${productsWithDiscount} товаров · макс. ${percent(bestDiscount)}` },
  ];
  return <>
    <Title title="Обзор рынка" description="Цены, скидки и наличие товаров у конкурентов" action={<a className="button primary" href="#/catalog">Открыть каталог <ArrowRight size={16} /></a>} />
    <div className="metrics">{cards.map(({ label, value, icon: Icon, tone, context }) => <section className="metric panel" key={label}>
      <div className={`metric-icon ${tone}`}><Icon size={19} strokeWidth={1.9} /></div><div className="metric-label">{label}</div><strong className="metric-value">{value}</strong><div className="metric-context">{context}</div>
    </section>)}</div>
    <CollectionSummary />
    <Suspense fallback={<Pending />}><DashboardCharts offers={data.offers} history={data.history} serverTrend={ov?.trend} /></Suspense>
    <Changes data={data} />
  </>;
}

type ProductRow = { product: Product; price: number | null; updated?: string };
function productRows(data: CatalogData): ProductRow[] {
  const byProduct = new Map<number, Offer[]>();
  for (const offer of data.offers) {
    const group = byProduct.get(offer.product_id) ?? [];
    group.push(offer);
    byProduct.set(offer.product_id, group);
  }
  return data.products.map(product => {
    const offers = byProduct.get(product.id) ?? [];
    const updated = offers.reduce<string | undefined>((latest, offer) => !latest || timestamp(latest) < timestamp(offer.updated_at) ? offer.updated_at : latest, undefined);
    return { product, price: cheapest(comparisonOffers(offers)), updated };
  });
}

export function Catalog({ data, initialQuery }: { data: CatalogData; initialQuery: string }) {
  const [query, setQuery] = useState(initialQuery);
  const [category, setCategory] = useState('');
  const [brand, setBrand] = useState('');
  const [sort, setSort] = useState('name');
  const clean = query.trim().toLocaleLowerCase('ru');
  const compactQuery = clean.replace(/[\s-]+/g, '');
  const rows = productRows(data).filter(({ product }) => {
    const fields = [product.name, product.article, product.brand, product.model];
    const textMatch = fields.some(value => value?.toLocaleLowerCase('ru').includes(clean));
    const articleMatch = !!compactQuery && [product.article, product.model].some(value => value?.toLocaleLowerCase('ru').replace(/[\s-]+/g, '').includes(compactQuery));
    return (!category || product.category === category) && (!brand || product.brand === brand) && (!clean || textMatch || articleMatch);
  }).sort((a, b) => {
    if (sort === 'updated') return (b.updated ? timestamp(b.updated) : 0) - (a.updated ? timestamp(a.updated) : 0);
    if (sort !== 'name') {
      if (a.price === null) return b.price === null ? 0 : 1;
      if (b.price === null) return -1;
      return sort === 'low' ? a.price - b.price : b.price - a.price;
    }
    return a.product.name.localeCompare(b.product.name, 'ru');
  });
  return <>
    <Title title="Каталог товаров" description="Поиск по названию, модели или артикулу Ситилинка" />
    <Panel title={`Товары · ${rows.length} из ${data.products.length}`}>
      <div className="filters">
        <label className="field grow"><span>Поиск</span><div className="input-shell"><Search size={17} /><input placeholder="Например, ASUS или E1504TA" value={query} onChange={event => setQuery(event.target.value)} /></div></label>
        <Select label="Категория" value={category} change={setCategory}><option value="">Все категории</option>{sortedUnique(data.products.map(product => product.category)).map(value => <option key={value}>{value}</option>)}</Select>
        <Select label="Бренд" value={brand} change={setBrand}><option value="">Все бренды</option>{sortedUnique(data.products.map(product => product.brand)).map(value => <option key={value}>{value}</option>)}</Select>
        <Select label="Сортировка" value={sort} change={setSort}><option value="name">По названию</option><option value="low">Сначала дешевле</option><option value="high">Сначала дороже</option><option value="updated">Недавно обновлены</option></Select>
      </div>
      {!rows.length ? <Empty title="Товары не найдены" detail="Попробуйте изменить запрос или фильтры." /> : <div className="table-wrap"><table><thead><tr><th>Товар Ситилинка</th><th>Категория</th><th>Цена от</th><th>Обновлено</th><th><span className="sr-only">Карточка</span></th></tr></thead>
        <tbody>{rows.map(({ product, price, updated }) => <tr key={product.id}>
          <td><a className="product-link" href={`#/products/${product.id}`}>{product.name}</a><span className="row-secondary">{product.article || product.model || '—'}</span></td>
          <td>{product.category || '—'}</td><td className="nowrap"><strong>{money(price)}</strong></td><td className="nowrap">{updated ? formatDate(updated) : '—'}</td>
          <td><a className="icon-link" href={`#/products/${product.id}`} aria-label={`Открыть товар ${product.name}`}><ArrowRight size={18} /></a></td>
        </tr>)}</tbody>
      </table></div>}
    </Panel>
  </>;
}

function specValue(value: unknown): string {
  if (value == null) return '—';
  if (Array.isArray(value)) return value.map(specValue).join(', ');
  if (typeof value === 'object') return Object.entries(value).map(([key, item]) => `${key} — ${specValue(item)}`).join(', ');
  if (typeof value === 'boolean') return value ? 'Да' : 'Нет';
  return String(value);
}

export function Detail({ id, revision, retry }: { id: number; revision: number; retry: () => void }) {
  const request = useCallback((signal: AbortSignal) => loadProduct(id, signal), [id]);
  const result = useData(request, `${id}:${revision}`);
  return <>
    <a href="#/catalog" className="back"><ArrowLeft size={16} /> Каталог товаров</a>
    {result.status === 'loading' ? <Pending /> : result.status === 'error' ? <Problem message={result.error} retry={retry} /> : !result.data ? <Empty title="Товар не найден" /> : <DetailContent {...result.data} />}
  </>;
}

function DetailContent({ product, offers, history }: NonNullable<Awaited<ReturnType<typeof loadProduct>>>) {
  const own = offers.filter(offer => !isCompetitor(offer));
  const specifications = Object.entries(product.specifications);
  return <>
    <Title title={product.name} description={product.category ?? undefined} />
    <Panel title="О товаре">
      <dl className="specs"><div><dt>Производитель</dt><dd>{product.brand || '—'}</dd></div><div><dt>Модель</dt><dd>{product.model || '—'}</dd></div><div><dt>Идентификатор товара</dt><dd>{product.article || '—'}</dd></div><div><dt>Цена Ситилинка</dt><dd>{money(cheapest(own))}</dd></div></dl>
      {specifications.length > 0 && <dl className="specs extra-specs">{specifications.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{specValue(value)}</dd></div>)}</dl>}
    </Panel>
    <Panel title="Предложения магазинов" description={offers.length === 1 ? 'Пока есть одно подтверждённое предложение' : undefined} action={<a className="button secondary" href={`#/compare/${product.id}`}>Сравнить цены <ArrowRight size={16} /></a>}>
      <OffersTable offers={offers} />
    </Panel>
    <Suspense fallback={<Pending />}><PriceHistory key={product.id} history={filterHistory(history, offers)} /></Suspense>
  </>;
}

function SelectedHistory({ productId }: { productId: number }) {
  const [revision, setRevision] = useState(0);
  const request = useCallback((signal: AbortSignal) => api.history(productId, signal), [productId]);
  const result = useData(request, `${productId}:${revision}`);
  if (result.status === 'loading') return <Pending />;
  if (result.status === 'error') return <Problem message={result.error} retry={() => setRevision(value => value + 1)} />;
  return <PriceHistory key={productId} history={result.data} />;
}

export function ProductAnalysis({ data, id, type }: { data: CatalogData; id?: number; type: 'compare' | 'history' }) {
  const [sort, setSort] = useState('asc');
  const product = data.products.find(item => item.id === id) ?? data.products[0];
  const offers = data.offers.filter(offer => offer.product_id === product?.id).sort((a, b) => sort === 'asc' ? a.current_price - b.current_price : b.current_price - a.current_price);
  const comparable = comparisonOffers(offers);
  const low = cheapest(comparable);
  const high = comparable.length ? Math.max(...comparable.map(offer => offer.current_price)) : null;
  const best = comparable.filter(offer => offer.current_price === low);
  return <>
    <Title title={type === 'compare' ? 'Сравнение цен' : 'История цен'} description={type === 'compare' ? 'Подтверждённые предложения по одной модификации товара' : 'Изменение стоимости товара по магазинам'} />
    {!product ? <Panel title="Товары"><Empty title="Каталог пока пуст" /></Panel> : <>
      <div className="panel analysis-filter"><ProductSelect products={data.products} value={product.id} change={value => { window.location.hash = `#/${type}/${value}`; }} /><a className="button secondary" href={`#/products/${product.id}`}>Карточка товара <ArrowRight size={16} /></a></div>
      {type === 'history' ? <Suspense fallback={<Pending />}>
        {demoMode ? <PriceHistory key={product.id} history={filterHistory(data.history, offers)} /> : <SelectedHistory productId={product.id} />}
      </Suspense> : <>
        <div className="metrics">
          {[['Минимальная цена', money(low)], ['Максимальная цена', money(high)], ['Разница предложений', comparable.length > 1 && high != null && low != null ? money(high - low) : '—'], ['Минимум у магазина', best.map(item => item.store.name).filter((name, index, items) => items.indexOf(name) === index).join(', ') || '—']].map(([label, value]) => <section className="metric compact-metric panel" key={label}><div className="metric-label">{label}</div><strong className="metric-value">{value}</strong></section>)}
        </div>
        <Panel title="Цены конкурентов" description={offers.length === 1 ? 'Найдено одно подтверждённое предложение' : undefined} action={<Select label="Сортировка" value={sort} change={setSort}><option value="asc">Сначала дешевле</option><option value="desc">Сначала дороже</option></Select>}>
          <OffersTable offers={offers} />
        </Panel>
      </>}
    </>}
  </>;
}

export function Promotions({ data }: { data: CatalogData }) {
  const [store, setStore] = useState('');
  const [minimum, setMinimum] = useState('0');
  const eligible = data.offers.filter(offer => (offer.discount ?? 0) > 0 || !!offer.promotion?.trim());
  const rows = eligible.filter(offer => (!store || offer.store.name === store) && (offer.discount ?? 0) >= Number(minimum))
    .sort((a, b) => (b.discount ?? 0) - (a.discount ?? 0));
  const titles = new Map(data.products.map(product => [product.id, product.name]));
  return <>
    <Title title="Акции и скидки" description="Условия промо по последним наблюдениям магазинов" />
    <Panel title={`Предложения · ${rows.length}`}>
      <div className="filters"><Select label="Магазин" value={store} change={setStore}><option value="">Все магазины</option>{sortedUnique(eligible.map(offer => offer.store.name)).map(name => <option key={name}>{name}</option>)}</Select>
        <Select label="Размер скидки" value={minimum} change={setMinimum}><option value="0">Любой</option>{[5, 10, 20, 30].map(value => <option key={value} value={value}>От {value}%</option>)}</Select>
      </div>
      {!rows.length ? <Empty title="Акции не найдены" detail="Попробуйте изменить фильтры." /> : <div className="table-wrap"><table><thead><tr><th>Товар</th><th>Магазин</th><th>Цена до скидки</th><th>Текущая цена</th><th>Скидка</th><th>Условия</th></tr></thead>
        <tbody>{rows.map(offer => <tr key={offer.id}><td><a className="product-link" href={`#/products/${offer.product_id}`}>{titles.get(offer.product_id)}</a></td><td>{offer.store.name}{offer.is_demo && <span className="pill muted demo-pill">Демо</span>}</td><td>{money(offer.old_price)}</td><td><strong>{money(offer.current_price)}</strong></td><td>{offer.discount != null && offer.discount > 0 ? <span className="pill green">−{percent(offer.discount)}</span> : '—'}</td><td className="conditions">{offer.promotion || '—'}</td></tr>)}</tbody>
      </table></div>}
    </Panel>
  </>;
}

function website(value: string | null) {
  if (!value) return null;
  try { const url = new URL(value); return /^https?:$/.test(url.protocol) ? url.href : null; } catch { return null; }
}

export function Stores({ data }: { data: CatalogData }) {
  return <>
    <Title title="Магазины" description="Источники предложений и время последнего наблюдения" />
    {!data.stores.length ? <Panel title="Источники"><Empty title="Магазинов пока нет" /></Panel> :
      <div className="store-grid">{data.stores.map(store => {
        const offers = data.offers.filter(offer => offer.store.id === store.id);
        const latest = offers.reduce<Offer | undefined>((last, offer) => !last || timestamp(offer.updated_at) > timestamp(last.updated_at) ? offer : last, undefined);
        const url = website(store.website);
        return <section className="panel store-card" key={store.id}><div className="metric-icon blue"><StoreIcon size={20} /></div><h2>{store.name}</h2>
          <p>Предложений · {offers.length}</p><p>{latest ? `Данные от ${formatDate(latest.updated_at)} МСК` : 'Наблюдений пока нет'}</p>
          {url && <a className="product-link" href={url} target="_blank" rel="noreferrer">Сайт магазина <ExternalLink size={14} /></a>}</section>;
      })}</div>}
  </>;
}

export function Settings() {
  return <><Title title="Настройки" description="Источник данных и параметры подключения" />
    <Panel title="Подключение" action={<BarChart3 size={20} />}>
      <dl className="specs"><div><dt>Режим</dt><dd>{demoMode ? 'Демонстрация · снимки витрин' : 'API · FastAPI'}</dd></div>
        <div><dt>Адрес FastAPI</dt><dd>{apiUrl}</dd></div><div><dt>Часовой пояс</dt><dd>Москва · UTC+3</dd></div></dl>
      <p className="settings-note">Адрес сервера задаётся через VITE_API_URL. Чтобы переключить режим, измените VITE_DEMO_MODE и перезапустите приложение.</p>
    </Panel></>;
}
