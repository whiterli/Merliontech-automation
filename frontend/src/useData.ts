import { useEffect, useState } from 'react';
import { errorText } from './api';

type RequestState<T> = { key: string; status: 'loading' } | { key: string; status: 'error'; error: string } | { key: string; status: 'success'; data: T };

export function useData<T>(request: (signal: AbortSignal) => Promise<T>, key: string): RequestState<T> {
  const [state, setState] = useState<RequestState<T>>({ key, status: 'loading' });
  useEffect(() => {
    const controller = new AbortController();
    request(controller.signal).then(
      data => { if (!controller.signal.aborted) setState({ key, status: 'success', data }); },
      error => { if (!controller.signal.aborted) setState({ key, status: 'error', error: errorText(error) }); },
    );
    return () => controller.abort();
  }, [key, request]);
  return state.key === key ? state : { key, status: 'loading' };
}
