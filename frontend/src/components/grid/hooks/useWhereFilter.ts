import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

interface UseWhereFilterParams {
  activeQueryId: string | null;
  queryConnectionId: string | null;
  storedWhereClause: string;
  applyWhereFilter: (
    queryId: string,
    connectionId: string,
    whereClause: string
  ) => Promise<string | null>;
}

export function useWhereFilter({
  activeQueryId,
  queryConnectionId,
  storedWhereClause,
  applyWhereFilter,
}: UseWhereFilterParams) {
  const [whereClause, setWhereClause] = useState(storedWhereClause);
  const [whereFilterError, setWhereFilterError] = useState<string | null>(null);
  const queryScope = useRef<{ queryId: string | null } | null>(null);

  useLayoutEffect(() => {
    queryScope.current = { queryId: activeQueryId };
    return () => {
      queryScope.current = null;
    };
  }, [activeQueryId]);

  /* oxlint-disable react-hooks/exhaustive-deps -- intentionally triggered by activeQueryId change */
  useEffect(() => {
    setWhereClause(storedWhereClause);
    setWhereFilterError(null);
  }, [activeQueryId]);
  /* oxlint-enable react-hooks/exhaustive-deps */

  const applyForActiveQuery = useCallback(
    (queryId: string, connectionId: string, clause: string, clearErrorOnSuccess = false) => {
      const scope = queryScope.current;
      if (scope?.queryId !== queryId) return;

      applyWhereFilter(queryId, connectionId, clause).then((errorMessage) => {
        if (queryScope.current === scope && (errorMessage || clearErrorOnSuccess)) {
          setWhereFilterError(errorMessage);
        }
      });
    },
    [applyWhereFilter]
  );

  const whereKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLInputElement>) => {
      if (e.key === 'Enter' && activeQueryId && queryConnectionId) {
        applyForActiveQuery(activeQueryId, queryConnectionId, whereClause);
      }
    },
    [activeQueryId, queryConnectionId, whereClause, applyForActiveQuery]
  );

  const whereApply = useCallback(() => {
    if (activeQueryId && queryConnectionId) {
      applyForActiveQuery(activeQueryId, queryConnectionId, whereClause);
    }
  }, [activeQueryId, queryConnectionId, whereClause, applyForActiveQuery]);

  const whereChange = useCallback(
    (value: string) => {
      setWhereClause(value);
      if (value.trim() === '' && storedWhereClause !== '' && activeQueryId && queryConnectionId) {
        applyForActiveQuery(activeQueryId, queryConnectionId, '', true);
      }
    },
    [storedWhereClause, activeQueryId, queryConnectionId, applyForActiveQuery]
  );

  const whereClear = useCallback(() => {
    setWhereClause('');
    setWhereFilterError(null);
    if (activeQueryId && queryConnectionId) {
      applyForActiveQuery(activeQueryId, queryConnectionId, '');
    }
  }, [activeQueryId, queryConnectionId, applyForActiveQuery]);

  return {
    whereClause,
    setWhereClause,
    whereFilterError,
    setWhereFilterError,
    whereKeyDown,
    whereApply,
    whereClear,
    whereChange,
  };
}
