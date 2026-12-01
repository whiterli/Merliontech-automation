import { useMemo, useState } from 'react';
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { HistoryPoint, Offer } from './types';
import { formatDate, formatTick, money, number, timestamp } from './data';
import { Empty, Panel, Select } from './ui';

const palette = ['#2d6bff', '#1a4fd8', '#163a8a', '#4c86ff', '#0e2f73', '#7aa2ff'];
const axis = { fill: '#808080', fontSize: 11 };
const grid = <CartesianGrid vertical={false} stroke="#ededed" />;
const tool = { borderRadius: 12, borderColor: '#e6e6e6', fontSize: 12 };
const countFormat = (value: unknown) => typeof value === 'number' ? number(value) : '—';
const priceFormat = (value: unknown) => typeof value === 'number' ? money(value) : '—';
const timeFormat = (value: unknown) => typeof value === 'number' ? formatTick(value) : '';
const average = (values: number[]) => values.reduce((sum, value) => sum + value, 0) / values.length;
const compact = Intl.NumberFormat('ru', { notation: 'compact', maximumFractionDigits: 1 });
const tickMoney = (value: number) => `${compact.format(value)} ₽`;
const dayKey = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Moscow', year: 'numeric', month: '2-digit', day: '2-digit' });
const tickDay = (value: string) => value.slice(5).split('-').reverse().join('.');

function dailyAverage(history: HistoryPoint[]) {
  const days = new Map<string, Map<number, number>>();
  for (const point of [...history].sort((a, b) => timestamp(a.recorded_at) - timestamp(b.recorded_at))) {
    const key = dayKey.format(timestamp(point.recorded_at));
    const offers = days.get(key) ?? new Map<number, number>();
    offers.set(point.offer_id, point.price);
    days.set(key, offers);
  }
  return [...days].map(([day, offers]) => ({ day, price: average([...offers.values()]) }));
}

export function DashboardCharts({ offers, history }: { offers: Offer[]; history: HistoryPoint[] }) {
  const trend = useMemo(() => dailyAverage(history), [history]);
  const prices = new Map<string, number[]>();
  for (const offer of offers) {
    const group = prices.get(offer.store.name) ?? [];
    group.push(offer.current_price);
    prices.set(offer.store.name, group);
  }
  const byStore = [...prices].map(([store, values]) => ({ store, price: average(values) })).sort((a, b) => a.price - b.price);
  const discounted = offers.filter(offer => (offer.discount ?? 0) > 0);
  const buckets = [{ name: 'До 10%', min: 0, max: 10 }, { name: '10–20%', min: 10, max: 20 }, { name: '20–30%', min: 20, max: 30 }, { name: 'От 30%', min: 30, max: Infinity }].map(bucket => ({
    name: bucket.name, count: discounted.filter(offer => offer.discount! >= bucket.min && offer.discount! < bucket.max).length,
  }));
  const availability = [
    { name: 'В наличии', count: new Set(offers.filter(offer => offer.availability === true).map(offer => offer.product_id)).size, color: '#2d6bff' },
    { name: 'Нет в наличии', color: '#1a4fd8', count: 0 },
    { name: 'Неизвестно', color: '#c5d6ff', count: 0 },
  ];
  const states = new Map<number, Array<boolean | null>>();
  for (const offer of offers) {
    const values = states.get(offer.product_id) ?? [];
    values.push(offer.availability);
    states.set(offer.product_id, values);
  }
  for (const values of states.values()) {
    if (!values.includes(true)) availability[values.includes(null) ? 2 : 1].count++;
  }
  return <div className="charts-grid">
    <Panel title="Динамика средней цены" description="Последние наблюдения по предложениям за каждый день">
      {!trend.length ? <Empty title="История цен пока пуста" /> : <div className="chart" role="img" aria-label="Динамика средней цены"><ResponsiveContainer width="100%" height={205}><AreaChart data={trend} margin={{ top: 10, right: 16, left: 6 }}>
        <defs><linearGradient id="trend-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="#2d6bff" stopOpacity={0.28} /><stop offset="100%" stopColor="#2d6bff" stopOpacity={0.02} /></linearGradient></defs>
        {grid}<XAxis dataKey="day" tickFormatter={tickDay} tick={axis} axisLine={false} tickLine={false} /><YAxis tickFormatter={tickMoney} tick={axis} axisLine={false} tickLine={false} width={60} domain={['auto', 'auto']} /><Tooltip formatter={priceFormat} labelFormatter={value => tickDay(String(value))} contentStyle={tool} /><Area dataKey="price" name="Средняя цена" type="linear" fill="url(#trend-fill)" stroke="#2d6bff" strokeWidth={2.5} dot={{ r: 4 }} isAnimationActive={false} />
      </AreaChart></ResponsiveContainer></div>}
    </Panel>
    <Panel title="Цены по магазинам" description="Средние цены по доступным предложениям каждого магазина">
      {!byStore.length ? <Empty title="Нет предложений конкурентов" /> : <div className="chart" role="img" aria-label="Средняя цена по магазинам"><ResponsiveContainer width="100%" height={205}><BarChart data={byStore} layout="vertical" margin={{ right: 20 }}>
        <CartesianGrid horizontal={false} stroke="#eaf0f6" /><XAxis type="number" tickFormatter={tickMoney} tick={axis} axisLine={false} tickLine={false} /><YAxis type="category" dataKey="store" tick={axis} axisLine={false} tickLine={false} width={100} /><Tooltip formatter={priceFormat} contentStyle={tool} /><Bar name="Средняя цена" dataKey="price" fill="#2d6bff" radius={[0, 8, 8, 0]} maxBarSize={16} isAnimationActive={false} />
      </BarChart></ResponsiveContainer></div>}
    </Panel>
    <Panel title="Распределение скидок" description="Количество предложений по размеру скидки">
      {!discounted.length ? <Empty title="Нет предложений со скидкой" /> : <div className="chart" role="img" aria-label="Распределение скидок"><ResponsiveContainer width="100%" height={185}><BarChart data={buckets} margin={{ top: 8, right: 16 }}>
        {grid}<XAxis dataKey="name" tick={axis} axisLine={false} tickLine={false} /><YAxis tick={axis} width={35} allowDecimals={false} axisLine={false} tickLine={false} /><Tooltip formatter={countFormat} contentStyle={tool} /><Bar dataKey="count" name="Предложения" fill="#1a4fd8" radius={[8, 8, 0, 0]} maxBarSize={32} isAnimationActive={false} />
      </BarChart></ResponsiveContainer></div>}
    </Panel>
    <Panel title="Наличие товаров" description="По товарам с опубликованными предложениями">
      {!offers.length ? <Empty title="Нет сведений о наличии" /> : <div className="chart" role="img" aria-label="Количество товаров по наличию"><ResponsiveContainer width="100%" height={185}><BarChart data={availability} margin={{ top: 8, right: 16 }}>
        {grid}<XAxis dataKey="name" tick={axis} axisLine={false} tickLine={false} /><YAxis tick={axis} width={35} allowDecimals={false} axisLine={false} tickLine={false} /><Tooltip formatter={countFormat} contentStyle={tool} /><Bar dataKey="count" name="Товары" radius={[8, 8, 0, 0]} maxBarSize={32} isAnimationActive={false}>{availability.map(item => <Cell key={item.name} fill={item.color} />)}</Bar>
      </BarChart></ResponsiveContainer></div>}
    </Panel>
  </div>;
}

export function PriceHistory({ history }: { history: HistoryPoint[] }) {
  const [period, setPeriod] = useState('all');
  const ordered = [...history].sort((a, b) => timestamp(a.recorded_at) - timestamp(b.recorded_at) || a.id - b.id);
  const first = ordered[0];
  const last = ordered.at(-1);
  const span = first && last ? (timestamp(last.recorded_at) - timestamp(first.recorded_at)) / 86400000 : 0;
  const options = [7, 30, 90].filter(days => days < span);
  const start = last && options.includes(Number(period)) ? timestamp(last.recorded_at) - Number(period) * 86400000 : -Infinity;
  const points = new Map<number, { time: number } & Record<string, number>>();
  const series = new Map<string, string>();
  for (const observation of ordered) {
    const time = timestamp(observation.recorded_at);
    if (time < start) continue;
    const row: { time: number } & Record<string, number> = points.get(time) ?? { time };
    const key = "offer_" + observation.offer_id + (observation.is_demo ? "_demo" : "");
    row[key] = observation.price;
    points.set(time, row);
    series.set(key, observation.store_name + (observation.is_demo ? " · Демо" : ""));
  }
  const rows = [...points.values()];
  const observations = ordered.filter(point => timestamp(point.recorded_at) >= start).slice(-12).reverse();
  const availabilityLabels: Record<string, string> = { in_stock: 'В наличии', out_of_stock: 'Нет в наличии' };
  const precision = rows.length > 1 && rows.at(-1)!.time - rows[0].time < 60000;
  const seconds = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: 'Europe/Moscow' });
  const tick = precision ? (value: number) => seconds.format(value) : formatTick;
  return <Panel title="История цен" description="Наблюдения по предложениям конкурентов · время МСК" action={options.length > 0 && <Select label="Период" change={setPeriod} value={options.includes(Number(period)) ? period : 'all'}><option value="all">Вся история</option>{options.map(days => <option key={days} value={days}>Последние {days} дн.</option>)}</Select>}>
    {!rows.length ? <Empty title="История цен пока пуста" detail="График появится после первого наблюдения." /> :
      <><div className="chart history-chart" role="img" aria-label="История цен выбранного товара"><ResponsiveContainer width="100%" height={285}>
        <LineChart data={rows} margin={{ top: 12, right: 26, left: 8 }}>
          {grid}<XAxis dataKey="time" type="number" scale="time" domain={['dataMin', 'dataMax']} ticks={rows.length <= 8 ? rows.map(row => row.time) : undefined} tickFormatter={tick} tick={axis} axisLine={false} tickLine={false} />
          <YAxis domain={['auto', 'auto']} tickFormatter={tickMoney} tick={axis} axisLine={false} tickLine={false} width={67} /><Legend wrapperStyle={{ fontSize: 12 }} />
          <Tooltip formatter={priceFormat} labelFormatter={value => precision ? tick(Number(value)) : timeFormat(value)} contentStyle={tool} />
          {[...series].map(([id, store], index) => <Line key={id} dataKey={id} name={Array.from(series.values()).filter(value => value === store).length > 1 ? `${store} · #${id}` : store}
            type="linear" connectNulls stroke={palette[index % palette.length]} strokeWidth={2.5} dot={{ r: rows.length > 60 ? 0 : 4 }} isAnimationActive={false} />)}
        </LineChart>
      </ResponsiveContainer></div>
      <details className="history-observations">
        <summary>Последние наблюдения ({observations.length})</summary>
        <div className="table-wrap"><table>
          <thead><tr><th>Время МСК</th><th>Источник</th><th>Цена</th><th>Наличие</th></tr></thead>
          <tbody>{observations.map(point => <tr key={point.id}>
            <td>{formatDate(point.recorded_at)}</td>
            <td>{point.store_name}{point.is_demo && <span className="pill muted demo-pill">Демо</span>}</td>
            <td>{money(point.price)}{point.availability_status === 'out_of_stock' && <span className="row-secondary">Последняя известная</span>}</td>
            <td>{availabilityLabels[point.availability_status ?? ''] ?? 'Неизвестно'}</td>
          </tr>)}</tbody>
        </table></div>
      </details></>}
  </Panel>;
}
