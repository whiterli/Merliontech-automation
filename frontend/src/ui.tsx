import type { ReactNode } from 'react';
import { ArrowDown, ArrowUp, Database, ExternalLink, RefreshCw, AlertCircle, PackageSearch, Star } from 'lucide-react';
import { formatDate, money, percent, timestamp } from './data';
import type { CatalogData, HistoryPoint, Offer, Product } from './types';

export function Pending() {
  return <div className="status panel" role="status"><RefreshCw className="spin" size={23} /><strong>Загружаем данные</strong></div>;
}

export function Problem({ message, retry }: { message: string; retry: () => void }) {
  return <div className="status panel" role="alert"><AlertCircle size={25} /><strong>Не удалось загрузить данные</strong><p>{message}</p><button className="button primary" onClick={retry}>Повторить загрузку</button></div>;
}

export function Empty({ title, detail }: { title: string; detail?: string }) {
  return <div className="empty"><PackageSearch size={23} /><strong>{title}</strong>{detail && <p>{detail}</p>}</div>;
}

export function Panel({ title, description, children, action }: { title: string; description?: string; children: ReactNode; action?: ReactNode }) {
  return <section className="panel">
    <div className="panel-head"><div><h2>{title}</h2>{description && <p>{description}</p>}</div>{action}</div>
    {children}
  </section>;
}

export function Select({ label, value, change, children }: { label: string; value: string; change: (value: string) => void; children: ReactNode }) {
  return <label className="field"><span>{label}</span><select aria-label={label} value={value} onChange={event => change(event.target.value)}>{children}</select></label>;
}

export function ProductSelect({ products, value, change }: { products: Product[]; value?: number; change: (id: number) => void }) {
  return <Select label="Товар Ситилинка" value={value?.toString() ?? ''} change={value => change(Number(value))}>
    {products.map(product => <option key={product.id} value={product.id}>{product.name}</option>)}
  </Select>;
}

export function Availability({ value }: { value: boolean | null }) {
  // «В наличии» — не выгода, поэтому зелёный здесь не про скидку, а про состояние.
  return <span className={`pill ${value === true ? 'green' : value === false ? 'red' : 'neutral'}`}><i />{value === true ? 'В наличии' : value === false ? 'Нет в наличии' : 'Неизвестно'}</span>;
}

const statusMeta: Record<string, { label: string; className: string }> = {
  success: { label: 'Успешно', className: 'ok' },
  partial: { label: 'Частично', className: 'warn' },
  failed: { label: 'Ошибка', className: 'bad' },
  never_run: { label: 'Не запускался', className: 'never' },
};

export function StatusPill({ status }: { status: string }) {
  const meta = statusMeta[status] ?? { label: status, className: 'never' };
  return <span className={`status-pill ${meta.className}`}><i />{meta.label}</span>;
}

function offerPageUrl(value: string | null) {
  // Сидированные демо-предложения имеют заглушку example.invalid — такую ссылку не показываем.
  if (!value) return null;
  try {
    const url = new URL(value);
    return /^https?:$/.test(url.protocol) && !url.hostname.endsWith('example.invalid') ? url.href : null;
  } catch { return null; }
}

export function OffersTable({ offers, highlight = true }: { offers: Offer[]; highlight?: boolean }) {
  const live = offers.filter(offer => !offer.is_demo);
  const ranking = live.length ? live : offers;
  const eligible = ranking.filter(offer => offer.availability === true);
  const best = (eligible.length ? eligible : ranking.filter(offer => offer.availability == null))
    .reduce<Offer | undefined>((lowest, offer) => !lowest || offer.current_price < lowest.current_price ? offer : lowest, undefined);
  if (!offers.length) return <Empty title="Нет предложений конкурентов" detail="Они появятся после загрузки и сопоставления карточек." />;
  return <div className="table-wrap"><table><thead><tr><th scope="col">Магазин</th><th scope="col">Текущая цена</th><th scope="col">Цена до скидки</th><th scope="col">Скидка</th><th scope="col">Наличие</th><th scope="col">Условия акции</th><th scope="col">Обновлено</th><th scope="col"><span className="sr-only">Страница предложения</span></th></tr></thead>
    <tbody>{offers.map(offer => <tr key={offer.id} className={highlight && offer.id === best?.id ? 'best-row' : undefined}>
      <td><strong>{offer.store.name}</strong>{offer.is_demo && <span className="pill muted demo-pill">Демо</span>}<span className="row-secondary">Арт. {offer.external_article}</span>{highlight && offer.id === best?.id && <span className="best-tag"><Star size={13} />{offer.is_demo ? 'Минимум витрин кейса' : offer.availability ? 'Лучшая в наличии' : 'Минимальная цена'}</span>}</td>
      <td><strong className="nowrap">{money(offer.current_price)}</strong></td><td>{money(offer.old_price)}</td>
      <td>{offer.discount != null && offer.discount > 0 ? <span className="pill green">−{percent(offer.discount)}</span> : '—'}</td>
      <td><Availability value={offer.availability} /></td><td className="conditions">{offer.promotion_description || offer.promotion || '—'}</td>
      <td className="nowrap">{formatDate(offer.updated_at)}</td>
      <td>{offerPageUrl(offer.product_url) ? <a className="icon-link" href={offerPageUrl(offer.product_url)!} target="_blank" rel="noreferrer" aria-label={`Открыть страницу предложения в магазине ${offer.store.name}`} title="Открыть страницу предложения"><ExternalLink size={17} /></a> : '—'}</td>
    </tr>)}</tbody>
  </table></div>;
}

export function Updated({ value }: { value?: string }) {
  return <span className="updated"><Database size={15} />{value ? `Данные от ${formatDate(value)} МСК` : 'Данных пока нет'}</span>;
}

function lastChanges(offers: Offer[], history: HistoryPoint[]) {
  const lookup = new Map<number, HistoryPoint[]>();
  for (const p of history) {
    const points = lookup.get(p.offer_id) ?? [];
    points.push(p);
    lookup.set(p.offer_id, points);
  }
  return offers.flatMap(offer => {
    const points = (lookup.get(offer.id) ?? []).sort((a, b) => timestamp(a.recorded_at) - timestamp(b.recorded_at) || a.id - b.id);
    return points.slice(1).flatMap((current, index) => {
      const previous = points[index];
      if (previous.is_demo !== current.is_demo || previous.price <= 0 || previous.price === current.price) return [];
      return [{ offer, current, previous, percent: (current.price - previous.price) / previous.price * 100 }];
    });
  }).sort((a, b) => timestamp(b.current.recorded_at) - timestamp(a.current.recorded_at)).slice(0, 10);
}

export function Changes({ data }: { data: CatalogData }) {
  const rows = lastChanges(data.offers, data.history);
  const titles = new Map(data.products.map(product => [product.id, product.name]));
  return <Panel title="Последние изменения" description="Разница между последовательными наблюдениями по одному предложению">
    {!rows.length ? <Empty title="Изменений пока нет" detail="Новые значения появятся здесь, когда цена изменится между наблюдениями." /> :
      <div className="table-wrap"><table><thead><tr><th>Товар</th><th>Магазин</th><th>Предыдущая цена</th><th>Новая цена</th><th>Изменение</th><th>Время</th></tr></thead>
        <tbody>{rows.map(({ offer, current, previous, percent: delta }) => <tr key={current.id}>
          <td><a className="product-link" href={`#/products/${offer.product_id}`}>{titles.get(offer.product_id)}</a></td>
          <td>{offer.store.name}{current.is_demo && <span className="pill muted demo-pill">Демо</span>}</td><td>{money(previous.price)}</td><td>{money(current.price)}</td>
          <td><span className={`pill ${delta < 0 ? 'green' : 'red'}`}>{delta < 0 ? <ArrowDown size={13} /> : <ArrowUp size={13} />}{percent(Math.abs(delta))}</span></td>
          <td className="nowrap">{formatDate(current.recorded_at)}</td>
        </tr>)}</tbody>
      </table></div>}
  </Panel>;
}
