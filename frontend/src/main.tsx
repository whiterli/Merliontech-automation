import { useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Activity, BarChart3, Clock3, LayoutDashboard, List, Menu, RefreshCw, Search, ScanSearch, Settings as SettingsIcon, Store, Tag, X, Radio } from 'lucide-react';
import { dataLabel, demoMode } from './api';
import { Collection } from './collection';
import { Reviews } from './reviews';
import { loadCatalog, timestamp } from './data';
import { Catalog, Detail, Overview, ProductAnalysis, Promotions, Settings, Stores } from './pages';
import { Pending, Problem, Updated } from './ui';
import { useData } from './useData';
import './styles.css';

const navigation = [
  { key: 'home', label: 'Главная', icon: LayoutDashboard }, { key: 'catalog', label: 'Каталог товаров', icon: List },
  { key: 'compare', label: 'Сравнение цен', icon: BarChart3 }, { key: 'history', label: 'История цен', icon: Clock3 },
  { key: 'promotions', label: 'Акции и скидки', icon: Tag }, { key: 'stores', label: 'Магазины', icon: Store },
  { key: 'collection', label: 'Сбор данных', icon: Activity },
  { key: 'reviews', label: 'Проверка совпадений', icon: ScanSearch },
  { key: 'settings', label: 'Настройки', icon: SettingsIcon },
] as const;
const currentRoute = () => window.location.hash.slice(1) || '/home';

function App() {
  const [route, setRoute] = useState(currentRoute);
  const [revision, setRevision] = useState(0);
  const [drawer, setDrawer] = useState(false);
  const [search, setSearch] = useState('');
  const result = useData(loadCatalog, String(revision));
  const retry = useCallback(() => setRevision(value => value + 1), []);
  const [path, params] = route.split('?', 2);
  const [, page, rawId] = path.split('/');
  const id = /^\d+$/.test(rawId ?? '') ? Number(rawId) : undefined;
  const section = page === 'products' ? 'catalog' : navigation.find(item => item.key === page)?.key ?? 'home';
  const title = navigation.find(item => item.key === section)?.label ?? 'Главная';
  useEffect(() => {
    const update = () => { setRoute(currentRoute()); setDrawer(false); window.scrollTo({ top: 0 }); };
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);
  useEffect(() => {
    if (!drawer) return;
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setDrawer(false); };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [drawer]);

  const snapshot = result.status === 'success' ? result.data : undefined;
  const latest = snapshot?.offers.reduce<string | undefined>((value, offer) => !value || timestamp(offer.updated_at) > timestamp(value) ? offer.updated_at : value, undefined);
  const catalog = snapshot;
  const query = new URLSearchParams(params).get('q') ?? '';

  return <div className="app-shell">
    <a className="skip-link" href="#content" onClick={event => { event.preventDefault(); document.getElementById('content')?.focus(); }}>К содержимому</a>
    {drawer && <button className="drawer-overlay" aria-label="Закрыть меню" onClick={() => setDrawer(false)} />}
    <aside id="navigation" className={`sidebar ${drawer ? 'open' : ''}`}>
      <a className="brand" href="#/home" onClick={() => setDrawer(false)}><span className="mark">M</span><span>MERLION<span>PRICE MONITOR</span></span></a>
      <button className="icon-button drawer-close" aria-label="Закрыть меню" onClick={() => setDrawer(false)}><X size={22} /></button>
      <p className="nav-label">Разделы</p>
      <nav aria-label="Основное меню">
        {navigation.map(({ key, label, icon: Icon }) => <a key={key} href={`#/${key}`} aria-current={section === key ? 'page' : undefined} onClick={() => setDrawer(false)}><Icon size={19} />{label}</a>)}
      </nav>
      <div className="sidebar-footer"><Radio size={17} /><span>{demoMode ? 'Снимки витрин' : 'Подключение к FastAPI'}</span></div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <button className="icon-button menu-toggle" aria-label="Открыть меню" aria-expanded={drawer} aria-controls="navigation" onClick={() => setDrawer(true)}><Menu size={23} /></button>
        <span className="breadcrumb">{title}</span>
        <form className="input-shell global-search" role="search" onSubmit={event => {
          event.preventDefault();
          window.location.hash = '#/catalog?' + new URLSearchParams({ q: search.trim() });
        }}><Search size={17} /><input type="search" aria-label="Найти товар" placeholder="Найти товар" value={search} onChange={event => setSearch(event.target.value)} /><button className="search-go" type="submit">Найти</button></form>
        <div className="top-actions"><Updated value={latest} /><button aria-label="Обновить данные" className="button secondary refresh" onClick={retry} disabled={result.status === 'loading'}><RefreshCw size={16} className={result.status === 'loading' ? 'spin' : ''} /><span>Обновить</span></button></div>
      </header>
      <main id="content" tabIndex={-1}>
        <div className="mobile-updated"><Updated value={latest} /></div>
        {dataLabel && <div className="demo-strip" role="status"><span className="demo-dot" />{dataLabel}</div>}
        {!demoMode && catalog?.demonstrative && <div className="demo-strip" role="status"><span className="demo-dot" />Предложения из учебных витрин отмечены «Демо». Розничные цены обновляются на странице «Сбор данных».</div>}
        {section === 'settings' ? <Settings /> : section === 'reviews' ? <Reviews revision={revision} onDecided={retry} /> : section === 'collection' ? <Collection onCollected={retry} /> : page === 'products' && id !== undefined ? <Detail id={id} revision={revision} retry={retry} /> :
          result.status === 'loading' ? <Pending /> : result.status === 'error' ? <Problem message={result.error} retry={retry} /> : catalog && (
            section === 'catalog' ? <Catalog key={route} data={catalog} initialQuery={query} /> :
            section === 'compare' || section === 'history' ? <ProductAnalysis type={section} data={catalog} id={id} /> :
            section === 'promotions' ? <Promotions data={catalog} /> :
            section === 'stores' ? <Stores data={snapshot!} /> : <Overview data={catalog} />
          )}
      </main>
    </div>
  </div>;
}

createRoot(document.getElementById('root')!).render(<App />);
