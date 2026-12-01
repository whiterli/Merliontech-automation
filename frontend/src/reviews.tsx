import { useState } from 'react';
import { api, demoMode, errorText } from './api';
import { formatDate, money } from './data';
import { Title } from './pages';
import { Empty, offerPageUrl, Panel, Pending, Problem } from './ui';
import { useData } from './useData';

export function Reviews({ revision, onDecided }: { revision: number; onDecided: () => void }) {
  const request = useData(api.pendingMatches, String(revision));
  const [busy, setBusy] = useState(false);
  const [confirmation, setConfirmation] = useState<number | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean }>();

  async function decide(id: number, decision: 'confirm' | 'reject') {
    setBusy(true);
    setFeedback(undefined);
    try {
      await api.decideMatch(id, decision);
      setFeedback({ text: decision === 'confirm' ? 'Совпадение подтверждено.' : 'Совпадение отклонено.' });
      setConfirmation(null);
      onDecided();
    } catch (error) {
      setFeedback({ text: errorText(error), error: true });
    } finally {
      setBusy(false);
    }
  }

  return <>
    <Title title="Проверка совпадений" description="Сверьте комплектацию товара с карточкой магазина." />
    {feedback && <p className="demo-strip" role={feedback.error ? 'alert' : 'status'}>{feedback.text}</p>}
    <Panel title="Ожидают решения">
      {demoMode ? <Empty title="Проверка доступна при подключении к API" /> :
        request.status === 'loading' ? <Pending /> :
        request.status === 'error' ? <Problem message={request.error} retry={onDecided} /> :
        !request.data.length ? <Empty title="Нет спорных совпадений" /> :
        <div className="table-wrap"><table>
          <thead><tr><th>Товар из каталога</th><th>Карточка магазина</th><th>Что проверить</th><th>Решение</th></tr></thead>
          <tbody>{request.data.map(row => {
            const url = offerPageUrl(row.candidate_url);
            return <tr key={row.id}>
              <td><a className="product-link" href={'#/products/' + row.product_id}>{row.reference_name}</a>
                <span className="row-secondary">{row.reference_article}</span></td>
              <td><strong>{row.store_name}</strong><span className="row-secondary">
                {url ? <a href={url} target="_blank" rel="noreferrer">{row.candidate_name}</a> : row.candidate_name}</span>
                <span className="row-secondary">Арт. {row.candidate_article} · {money(row.candidate_price)}</span>
                {row.observed_at && <span className="row-secondary">{formatDate(row.observed_at)} МСК</span>}</td>
              <td>{row.reasons.length ? <ul>{row.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul> : 'Сверьте модель, артикул и характеристики.'}</td>
              <td><div className="review-actions">
                {confirmation === row.id ? <>
                  <span>Карточка появится в сравнении цен.</span>
                  <button className="button primary" disabled={busy} onClick={() => decide(row.id, 'confirm')}>Да, привязать</button>
                  <button className="button secondary" disabled={busy} onClick={() => setConfirmation(null)}>Отмена</button>
                </> : <>
                  <button className="button secondary" disabled={busy} onClick={() => setConfirmation(row.id)}>Подтвердить</button>
                  <button className="button secondary" disabled={busy} onClick={() => decide(row.id, 'reject')}>Отклонить</button>
                </>}
              </div></td>
            </tr>;
          })}</tbody>
        </table></div>}
    </Panel>
  </>;
}
