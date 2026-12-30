import { act, renderHook } from '@testing-library/react';
import { useLayoutEffect } from 'react';
import { describe, expect, it, vi } from 'vite-plus/test';
import { useWhereFilter } from '../../components/grid/hooks/useWhereFilter';

interface SetupProps {
  activeQueryId: string | null;
  queryConnectionId: string | null;
  storedWhereClause: string;
}

function setup(
  initial: SetupProps = {
    activeQueryId: 'q1',
    queryConnectionId: 'c1',
    storedWhereClause: '',
  }
) {
  const applyWhereFilter = vi.fn().mockResolvedValue(null);
  const hook = renderHook(
    ({ activeQueryId, queryConnectionId, storedWhereClause }: SetupProps) =>
      useWhereFilter({
        activeQueryId,
        queryConnectionId,
        storedWhereClause,
        applyWhereFilter,
      }),
    { initialProps: initial }
  );
  return { hook, applyWhereFilter };
}

function deferredResponse() {
  let resolve = (_value: string | null): void => {
    throw new Error('Deferred response has not been initialized');
  };
  const promise = new Promise<string | null>((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}

const filterActions: {
  name: string;
  trigger: (filter: ReturnType<typeof useWhereFilter>) => void;
  clause: string;
}[] = [
  {
    name: 'Enter',
    trigger: (filter) =>
      filter.whereKeyDown({ key: 'Enter' } as React.KeyboardEvent<HTMLInputElement>),
    clause: 'id = 1',
  },
  { name: '適用', trigger: (filter) => filter.whereApply(), clause: 'id = 1' },
  { name: '解除', trigger: (filter) => filter.whereClear(), clause: '' },
  { name: '空入力', trigger: (filter) => filter.whereChange(''), clause: '' },
];

const filteredQuery: SetupProps = {
  activeQueryId: 'q1',
  queryConnectionId: 'c1',
  storedWhereClause: 'id = 1',
};

describe('useWhereFilter', () => {
  it('クエリ切り替え直後の最初のコミットから新しい WHERE 句とエラー状態を表示する', () => {
    const commits: { queryId: string | null; whereClause: string; error: string | null }[] = [];
    const applyWhereFilter = vi.fn().mockResolvedValue(null);
    const hook = renderHook(
      (props: SetupProps) => {
        const filter = useWhereFilter({ ...props, applyWhereFilter });
        useLayoutEffect(() => {
          commits.push({
            queryId: props.activeQueryId,
            whereClause: filter.whereClause,
            error: filter.whereFilterError,
          });
        });
        return filter;
      },
      { initialProps: { activeQueryId: 'q1', queryConnectionId: 'c1', storedWhereClause: '' } }
    );

    act(() => {
      hook.result.current.setWhereClause('age > 18');
      hook.result.current.setWhereFilterError('syntax error');
    });
    commits.length = 0;

    hook.rerender({
      activeQueryId: 'q2',
      queryConnectionId: 'c1',
      storedWhereClause: 'status = 1',
    });

    expect(commits).toEqual([{ queryId: 'q2', whereClause: 'status = 1', error: null }]);
    expect(applyWhereFilter).not.toHaveBeenCalled();
  });

  it.each(filterActions)(
    '$name: タブ切替後の古いエラーを表示しない',
    async ({ trigger, clause }) => {
      const { hook, applyWhereFilter } = setup(filteredQuery);
      const previousResponse = deferredResponse();
      applyWhereFilter.mockReturnValueOnce(previousResponse.promise);

      act(() => trigger(hook.result.current));
      expect(applyWhereFilter).toHaveBeenCalledWith('q1', 'c1', clause);

      hook.rerender({ ...filteredQuery, activeQueryId: 'q2', storedWhereClause: 'status = 1' });
      await act(async () => previousResponse.resolve('q1 error'));

      expect(hook.result.current.whereFilterError).toBeNull();
      expect(hook.result.current.whereClause).toBe('status = 1');
    }
  );

  it.each(filterActions)(
    '$name: 同じタブのエラーは再描画後も表示する',
    async ({ trigger, clause }) => {
      const { hook, applyWhereFilter } = setup(filteredQuery);
      const currentResponse = deferredResponse();
      applyWhereFilter.mockReturnValueOnce(currentResponse.promise);

      act(() => trigger(hook.result.current));
      expect(applyWhereFilter).toHaveBeenCalledWith('q1', 'c1', clause);

      hook.rerender({ ...filteredQuery });
      await act(async () => currentResponse.resolve('current error'));
      expect(hook.result.current.whereFilterError).toBe('current error');
    }
  );

  it('空入力による解除が後から成功しても、切替先タブのエラーを消さない', async () => {
    const { hook, applyWhereFilter } = setup(filteredQuery);
    const previousResponse = deferredResponse();
    applyWhereFilter.mockReturnValueOnce(previousResponse.promise);
    act(() => hook.result.current.whereChange(''));

    hook.rerender({ ...filteredQuery, activeQueryId: 'q2', storedWhereClause: 'status = 1' });
    applyWhereFilter.mockResolvedValueOnce('q2 error');
    await act(async () => hook.result.current.whereApply());
    expect(hook.result.current.whereFilterError).toBe('q2 error');

    await act(async () => previousResponse.resolve(null));
    expect(hook.result.current.whereFilterError).toBe('q2 error');
  });

  it('A→B→Aと戻っても、以前のAの応答が現在のAのエラーを上書きしない', async () => {
    const { hook, applyWhereFilter } = setup(filteredQuery);
    const previousResponse = deferredResponse();
    applyWhereFilter.mockReturnValueOnce(previousResponse.promise);
    act(() => hook.result.current.whereApply());

    hook.rerender({ ...filteredQuery, activeQueryId: 'q2' });
    hook.rerender(filteredQuery);
    applyWhereFilter.mockResolvedValueOnce('current q1 error');
    await act(async () => hook.result.current.whereApply());
    expect(hook.result.current.whereFilterError).toBe('current q1 error');

    await act(async () => previousResponse.resolve('previous q1 error'));
    expect(hook.result.current.whereFilterError).toBe('current q1 error');
  });

  it('同じタブでは空入力による解除が成功するとエラーが消える', async () => {
    const { hook, applyWhereFilter } = setup(filteredQuery);
    applyWhereFilter.mockResolvedValueOnce('current error');
    await act(async () => hook.result.current.whereApply());
    expect(hook.result.current.whereFilterError).toBe('current error');

    applyWhereFilter.mockResolvedValueOnce(null);
    await act(async () => hook.result.current.whereChange(''));
    expect(hook.result.current.whereFilterError).toBeNull();
  });

  it('アクティブクエリが切り替わると storedWhereClause に同期する', () => {
    const { hook } = setup();

    act(() => {
      hook.result.current.setWhereClause('age > 18');
    });
    expect(hook.result.current.whereClause).toBe('age > 18');

    hook.rerender({ activeQueryId: 'q2', queryConnectionId: 'c1', storedWhereClause: '' });

    expect(hook.result.current.whereClause).toBe('');
    expect(hook.result.current.whereFilterError).toBeNull();
  });

  it('保存された WHERE 句があるタブに切り替えるとそれを復元する', () => {
    const { hook } = setup();

    hook.rerender({
      activeQueryId: 'q2',
      queryConnectionId: 'c1',
      storedWhereClause: 'status = 1',
    });

    expect(hook.result.current.whereClause).toBe('status = 1');
  });

  it('同じクエリIDではリセットせず、applyWhereFilter も呼ばれない', () => {
    const { hook, applyWhereFilter } = setup();

    act(() => {
      hook.result.current.setWhereClause('id = 1');
    });

    hook.rerender({
      activeQueryId: 'q1',
      queryConnectionId: 'c1',
      storedWhereClause: '',
    });

    expect(hook.result.current.whereClause).toBe('id = 1');
    expect(applyWhereFilter).not.toHaveBeenCalled();
  });

  it('エラー表示も切り替え時にクリアする', () => {
    const { hook } = setup();

    act(() => {
      hook.result.current.setWhereFilterError('syntax error');
    });
    expect(hook.result.current.whereFilterError).toBe('syntax error');

    hook.rerender({ activeQueryId: 'q2', queryConnectionId: 'c1', storedWhereClause: '' });

    expect(hook.result.current.whereFilterError).toBeNull();
  });

  it('フィルタ適用中に入力が空になったら自動で applyWhereFilter("") を呼ぶ', async () => {
    const { hook, applyWhereFilter } = setup({
      activeQueryId: 'q1',
      queryConnectionId: 'c1',
      storedWhereClause: 'id = 1',
    });

    await act(async () => {
      hook.result.current.whereChange('');
    });

    expect(applyWhereFilter).toHaveBeenCalledWith('q1', 'c1', '');
    expect(hook.result.current.whereClause).toBe('');
  });

  it('storedWhereClause が既に空なら空入力で applyWhereFilter は呼ばれない', () => {
    const { hook, applyWhereFilter } = setup({
      activeQueryId: 'q1',
      queryConnectionId: 'c1',
      storedWhereClause: '',
    });

    act(() => {
      hook.result.current.whereChange('');
    });

    expect(applyWhereFilter).not.toHaveBeenCalled();
  });

  it('空白のみの入力も空扱いで自動解除する', async () => {
    const { hook, applyWhereFilter } = setup({
      activeQueryId: 'q1',
      queryConnectionId: 'c1',
      storedWhereClause: 'id = 1',
    });

    await act(async () => {
      hook.result.current.whereChange('   ');
    });

    expect(applyWhereFilter).toHaveBeenCalledWith('q1', 'c1', '');
  });

  it('非空入力では applyWhereFilter は呼ばれず、ローカル値のみ更新する', () => {
    const { hook, applyWhereFilter } = setup({
      activeQueryId: 'q1',
      queryConnectionId: 'c1',
      storedWhereClause: 'id = 1',
    });

    act(() => {
      hook.result.current.whereChange('age > 18');
    });

    expect(applyWhereFilter).not.toHaveBeenCalled();
    expect(hook.result.current.whereClause).toBe('age > 18');
  });
});
