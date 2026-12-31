import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test';
import { createERDiagramStore } from '../../store/erDiagramStore';

const diagramStore = createERDiagramStore();

vi.mock('../../api/providers', () => ({
  schemaProvider: {},
}));

describe('erDiagramStore - viewport & focus', () => {
  beforeEach(() => {
    diagramStore.setState({
      viewports: {},
      focusedNodeId: null,
      selectedPage: 'MAIN',
    });
  });

  afterEach(() => {
    diagramStore.setState({
      viewports: {},
      focusedNodeId: null,
    });
  });

  describe('saveViewport', () => {
    it('should save viewport for a page', () => {
      diagramStore.getState().saveViewport('MAIN', { x: 10, y: 20, zoom: 1.5 });
      expect(diagramStore.getState().viewports.MAIN).toEqual({
        x: 10,
        y: 20,
        zoom: 1.5,
      });
    });

    it('should update existing viewport', () => {
      const { saveViewport } = diagramStore.getState();
      saveViewport('MAIN', { x: 10, y: 20, zoom: 1.5 });
      saveViewport('MAIN', { x: 30, y: 40, zoom: 0.5 });
      expect(diagramStore.getState().viewports.MAIN).toEqual({
        x: 30,
        y: 40,
        zoom: 0.5,
      });
    });

    it('should store viewports for multiple pages independently', () => {
      const { saveViewport } = diagramStore.getState();
      saveViewport('MAIN', { x: 0, y: 0, zoom: 1 });
      saveViewport('SUB', { x: 100, y: 200, zoom: 0.8 });
      const { viewports } = diagramStore.getState();
      expect(viewports.MAIN).toEqual({ x: 0, y: 0, zoom: 1 });
      expect(viewports.SUB).toEqual({ x: 100, y: 200, zoom: 0.8 });
    });
  });

  describe('setFocusedNodeId', () => {
    it('should set focused node id', () => {
      diagramStore.getState().setFocusedNodeId('users');
      expect(diagramStore.getState().focusedNodeId).toBe('users');
    });

    it('should clear focused node id with null', () => {
      diagramStore.getState().setFocusedNodeId('users');
      diagramStore.getState().setFocusedNodeId(null);
      expect(diagramStore.getState().focusedNodeId).toBeNull();
    });
  });

  describe('clearDiagram', () => {
    it('should reset viewports and focusedNodeId', () => {
      const state = diagramStore.getState();
      state.saveViewport('MAIN', { x: 10, y: 20, zoom: 1 });
      state.setFocusedNodeId('users');
      state.clearDiagram();
      expect(diagramStore.getState().viewports).toEqual({});
      expect(diagramStore.getState().focusedNodeId).toBeNull();
    });
  });
});

describe('erDiagramStore - loadFromDatabase (#512 一括列取得)', () => {
  const pk = { name: 'id', type: 'int', size: 4, nullable: false, isPrimaryKey: true };

  beforeEach(() => {
    diagramStore.setState({ tables: [], relations: [], isLoading: false, error: null });
  });

  it('getAllColumns を 1 回だけ呼び、テーブル毎の getColumns を呼ばない', async () => {
    const { schemaProvider } = await import('../../api/providers');
    const getTables = vi.fn().mockResolvedValue({
      tables: [
        { schema: 'dbo', name: 'Users', type: 'TABLE' },
        { schema: 'dbo', name: 'Orders', type: 'TABLE' },
      ],
      loadTimeMs: 1,
    });
    const getAllColumns = vi.fn().mockResolvedValue([
      { schema: 'dbo', table: 'Users', columns: [pk] },
      { schema: 'dbo', table: 'Orders', columns: [pk] },
    ]);
    const getColumns = vi.fn();
    Object.assign(schemaProvider, { getTables, getAllColumns, getColumns });

    await diagramStore.getState().loadFromDatabase('conn-1', 'db1');

    expect(getAllColumns).toHaveBeenCalledTimes(1);
    expect(getColumns).not.toHaveBeenCalled();
    expect(diagramStore.getState().tables).toHaveLength(2);
  });

  it('getAllColumns 失敗時はテーブル毎の getColumns にフォールバックする', async () => {
    const { schemaProvider } = await import('../../api/providers');
    const getTables = vi.fn().mockResolvedValue({
      tables: [
        { schema: 'dbo', name: 'Users', type: 'TABLE' },
        { schema: 'dbo', name: 'Orders', type: 'TABLE' },
      ],
      loadTimeMs: 1,
    });
    const getAllColumns = vi.fn().mockRejectedValue(new Error('not supported'));
    const getColumns = vi.fn().mockResolvedValue([pk]);
    Object.assign(schemaProvider, { getTables, getAllColumns, getColumns });

    await diagramStore.getState().loadFromDatabase('conn-1', 'db1');

    expect(getColumns).toHaveBeenCalledTimes(2);
    expect(diagramStore.getState().tables).toHaveLength(2);
  });
  it.each(['Users', 'Rate%summary'])(
    '列取得の失敗を固定メッセージで記録し、残りのテーブルを読み込む (%s)',
    async (name) => {
      const { schemaProvider } = await import('../../api/providers');
      const { logger } = await import('../../utils/logger');
      const failure = new Error('columns unavailable');
      const getTables = vi.fn().mockResolvedValue({
        tables: [
          { schema: 'dbo', name, type: 'TABLE' },
          { schema: 'dbo', name: 'Orders', type: 'TABLE' },
        ],
        loadTimeMs: 1,
      });
      const getAllColumns = vi.fn().mockResolvedValue([]);
      const getColumns = vi.fn().mockRejectedValueOnce(failure).mockResolvedValueOnce([pk]);
      Object.assign(schemaProvider, { getTables, getAllColumns, getColumns });

      const originalInvoke = window.invoke;
      const invoke = vi.fn().mockResolvedValue(JSON.stringify({ success: true, data: null }));
      window.invoke = invoke;
      const warn = vi.spyOn(console, 'warn');
      logger.clearLogs();

      try {
        await diagramStore.getState().loadFromDatabase('conn-1', 'db1');
        await logger.forceFlush();

        expect(warn).toHaveBeenCalledExactlyOnceWith(
          'Failed to load columns for',
          `dbo.${name}:`,
          failure
        );
        const message = `Failed to load columns for dbo.${name}: ${failure}`;
        expect(logger.getLogs()).toContain(message);
        expect(invoke).toHaveBeenCalledWith(expect.stringContaining(message));
        expect(diagramStore.getState().tables.map((table) => table.id)).toEqual(['dbo.Orders']);
        expect(diagramStore.getState().error).toBeNull();
        expect(diagramStore.getState().isLoading).toBe(false);
      } finally {
        warn.mockRestore();
        window.invoke = originalInvoke;
        logger.clearLogs();
      }
    }
  );
});
