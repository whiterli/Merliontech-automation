import { useCallback, useEffect, useRef, useState } from 'react';
import { Activity, Play } from 'lucide-react';
import { api, demoMode, errorText } from './api';
import { formatDate } from './data';
import type { CollectionRun, CollectionStatus } from './types';
import { Empty, Panel, Pending, Problem, StatusPill } from './ui';
import { useData } from './useData';
import { Title } from './pages';

export const duration = (ms: number | null) =>
  ms == null ? '—' : ms < 1000 ? `${ms} мс` : `${(ms / 1000).toFixed(1).replace('.', ',')} с`;

const POLL_MS = 5000;

function RunReport({ result }: { result: CollectionRun }) {
  return <Panel title="Результат последнего запуска" description="Отчёт вернул backend сразу после завершения сбора">
    <div className="table-wrap"><table><thead><tr><th>Источник</th><th>Статус</th><th>Запрошено</th><th>Найдено</th><th>Сохранено</th><th>Обновлено</th><th>Ошибки и ограничения</th></tr></thead>
      <tbody>{result.sources.map(source => <tr key={source.key}>
        <td><strong>{source.store}</strong>{source.is_demo && <span className="pill muted demo-pill">Демо</span>}<span className="row-secondary">{source.key}</span></td>
        <td><StatusPill status={source.status} /></td>
        <td>{source.products_requested}</td><td>{source.products_found}</td><td>{source.offers_saved}</td><td>{source.offers_updated}</td>
        <td className="conditions">
          {source.limitation && <span className="log-note">Ограничение: {source.limitation}</span>}
          {source.errors.length > 0 && <span className="log-note">{source.errors.join('; ')}</span>}
          {!source.limitation && !source.errors.length && (source.not_found.length ? `Не найдено: ${source.not_found.length}` : '—')}
        </td>
      </tr>)}</tbody>
    </table></div>
  </Panel>;
}

export function Collection({ onCollected }: { onCollected: () => void }) {
  const [revision, setRevision] = useState(0);
  const [tick, setTick] = useState(0);
  const [launching, setLaunching] = useState(false);
  const [runResult, setRunResult] = useState<CollectionRun | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const sourcesRequest = useCallback(
    (signal: AbortSignal) => demoMode ? Promise.resolve([]) : api.collectionSources(signal), []);
  const historyRequest = useCallback(
    (signal: AbortSignal) => demoMode ? Promise.resolve({ items: [], total: 0, limit: 50, offset: 0 }) : api.collectionHistory(signal), []);
  const statusRequest = useCallback(
    (signal: AbortSignal) => demoMode ? Promise.resolve(null) : api.collectionStatus(signal), []);
  const sources = useData(sourcesRequest, `sources:${revision}`);
  const history = useData(historyRequest, `history:${revision}`);
  const status = useData(statusRequest, `status:${tick}`);
  const lastStatus = useRef<CollectionStatus | null>(null);
  const info = status.status === 'success' ? status.data : lastStatus.current;
  const remoteRunning = !!info?.running;
  const wasRunning = useRef(false);

  // Пока идёт сбор, опрашиваем статус; по завершении обновляем журнал и каталог.
  useEffect(() => {
    if (demoMode) return;
    const timer = setInterval(() => setTick(value => value + 1), POLL_MS);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    if (status.status !== 'success') return;
    lastStatus.current = status.data;
    if (wasRunning.current && !remoteRunning) {
      setRevision(value => value + 1);
      onCollected();
    }
    wasRunning.current = remoteRunning;
  }, [remoteRunning, status, onCollected]);

  const busy = launching || remoteRunning;
  const nextRun = info?.jobs.find(job => job.id === 'collect-catalog-full-cycle')?.next_run_at;

  const run = async () => {
    setLaunching(true);
    setRunError(null);
    setRunResult(null);
    try {
      const result = await api.runCollection();
      setRunResult(result);
      setRevision(value => value + 1);
      setTick(value => value + 1);
      onCollected();
    } catch (error) {
      setRunError(errorText(error));
      setTick(value => value + 1);
    } finally {
      setLaunching(false);
    }
  };

  return <>
    <Title title="Сбор данных" description="Статусы источников, журнал запусков парсеров и ручной сбор цен" action={!demoMode &&
      <button className="button primary" onClick={run} disabled={busy}>
        {busy ? <Activity size={16} className="spin" /> : <Play size={16} />}<span>{busy ? 'Сбор выполняется…' : 'Запустить сбор'}</span>
      </button>} />
    {remoteRunning && info?.current && <div className="demo-strip" role="status"><Activity size={15} className="spin" />
      Сбор выполняется с {formatDate(info.current.started_at)} МСК · {info.current.trigger === 'manual' ? 'запущен вручную' : 'запущен планировщиком'} · повторный запуск заблокирован</div>}
    {!demoMode && info && !info.running && <div className="demo-strip scheduler-strip" role="status"><span className="demo-dot" />
      {info.scheduler_enabled
        ? `Планировщик: полный цикл каждые ${info.parsers_interval_minutes} мин${nextRun ? ` · следующий запуск ${formatDate(nextRun)} МСК` : ''}`
        : 'Планировщик отключён (SCHEDULER_ENABLED=false) · доступен только ручной запуск'}</div>}
    {demoMode && <div className="demo-strip" role="status"><span className="demo-dot" />Демонстрационный режим: сбор данных недоступен, журнал относится к реальному API. Отключите VITE_DEMO_MODE, чтобы работать с живыми источниками.</div>}
    {runError && <Problem message={runError} retry={run} />}
    {runResult && <RunReport result={runResult} />}
    <Panel title="Источники и последний сбор" description="Рабочие парсеры и источники с техническими ограничениями">
      {sources.status === 'loading' ? <Pending /> : sources.status === 'error' ? <Problem message={sources.error} retry={() => setRevision(value => value + 1)} /> :
        !sources.data.length ? <Empty title="Источники не настроены" detail="Backend не вернул ни одного источника сбора." /> :
          <div className="table-wrap"><table><thead><tr><th>Источник</th><th>Статус</th><th>Последний запуск</th><th>Найдено товаров</th><th>Ошибок</th><th>Длительность</th></tr></thead>
            <tbody>{sources.data.map(item => <tr key={item.source}>
              <td><strong>{item.source}</strong>{item.last_run?.is_demo && <span className="pill muted demo-pill">Демо</span>}</td>
              <td><StatusPill status={item.status} /></td>
              <td className="nowrap">{item.last_run ? formatDate(item.last_run.started_at) : '—'}</td>
              <td>{item.last_run?.products_found ?? '—'}</td>
              <td>{item.last_run?.errors_count ?? '—'}</td>
              <td className="nowrap">{duration(item.last_run?.duration_ms ?? null)}</td>
            </tr>)}</tbody>
          </table></div>}
    </Panel>
    <Panel title="Журнал запусков парсеров" description="Последние запуски сбора и сообщения об ошибках">
      {history.status === 'loading' ? <Pending /> : history.status === 'error' ? <Problem message={history.error} retry={() => setRevision(value => value + 1)} /> :
        !history.data.items.length ? <Empty title="Запусков пока не было" detail={demoMode ? 'В демонстрационном режиме журнал не ведётся.' : 'Запустите сбор вручную или дождитесь планового запуска.'} /> :
          <div className="table-wrap"><table><thead><tr><th>Начало</th><th>Источник</th><th>Статус</th><th>Найдено</th><th>Обновлено</th><th>Ошибок</th><th>Длительность</th><th>Сообщение</th></tr></thead>
            <tbody>{history.data.items.map(log => <tr key={log.id}>
              <td className="nowrap">{formatDate(log.started_at)}</td>
              <td><strong>{log.source || '—'}</strong>{log.is_demo && <span className="pill muted demo-pill">Демо</span>}</td>
              <td><StatusPill status={log.status} /></td>
              <td>{log.products_found}</td><td>{log.products_updated}</td><td>{log.errors_count}</td>
              <td className="nowrap">{duration(log.duration_ms)}</td>
              <td className="conditions">{log.error_message || '—'}</td>
            </tr>)}</tbody>
          </table></div>}
    </Panel>
  </>;
}
