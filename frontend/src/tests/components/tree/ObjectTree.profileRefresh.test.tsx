import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vite-plus/test';
import type { IpcInvoker } from '../../../api/ipc/ipc-invoker';
import { __getIpcInvokerForTest, __setIpcInvokerForTest } from '../../../api/providers';
import type { ConnectionProfile } from '../../../api/providers/connection-profile';
import { ObjectTree } from '../../../components/tree/ObjectTree';
import { useConnectionStore } from '../../../store/connectionStore';

type ProfileResponse = { profiles: ConnectionProfile[] };

function deferred<T>() {
  let resolve: (value: T) => void = () => {
    throw new Error('Promise executor has not run');
  };
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

function profile(id: string, name: string, folderPath: string): ConnectionProfile {
  return {
    id,
    name,
    folderPath,
    server: 'localhost',
    database: 'db',
    username: 'sa',
    useWindowsAuth: false,
  };
}

it('keeps the latest profile tree when an older refresh completes last', async () => {
  const originalInvoker = __getIpcInvokerForTest();
  const older = deferred<ProfileResponse>();
  const newer = deferred<ProfileResponse>();
  const work = profile('work', 'Work DB', 'Work');
  const initial = profile('initial', 'Initial DB', 'Personal');
  const latest = profile('latest', 'Latest DB', 'New');
  const stale = profile('stale', 'Stale DB', 'Personal');

  const invoke = vi
    .fn<IpcInvoker['invoke']>()
    .mockResolvedValueOnce({ profiles: [work, initial] })
    .mockReturnValueOnce(older.promise)
    .mockReturnValueOnce(newer.promise);

  __setIpcInvokerForTest({ invoke });
  useConnectionStore.setState(useConnectionStore.getInitialState());
  try {
    render(<ObjectTree filter="" />);
    await screen.findByText(initial.name);
    fireEvent.click(screen.getByTitle('Work'));
    expect(screen.getByTitle('Work')).toHaveAttribute('aria-expanded', 'false');

    act(() => useConnectionStore.getState().incrementProfileVersion());
    act(() => useConnectionStore.getState().incrementProfileVersion());
    expect(invoke.mock.calls).toEqual([
      ['getConnectionProfiles', {}],
      ['getConnectionProfiles', {}],
      ['getConnectionProfiles', {}],
    ]);

    await act(async () => {
      newer.resolve({ profiles: [work, latest] });
    });
    expect(screen.getByText(latest.name)).toBeInTheDocument();
    expect(screen.queryByText(initial.name)).not.toBeInTheDocument();

    await act(async () => {
      older.resolve({ profiles: [stale] });
    });
    expect(screen.getByText(latest.name)).toBeInTheDocument();
    expect(screen.getByTitle('Work')).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText(work.name)).not.toBeInTheDocument();
    expect(screen.queryByText(stale.name)).not.toBeInTheDocument();
  } finally {
    cleanup();
    __setIpcInvokerForTest(originalInvoker);
    useConnectionStore.setState(useConnectionStore.getInitialState());
  }
});
