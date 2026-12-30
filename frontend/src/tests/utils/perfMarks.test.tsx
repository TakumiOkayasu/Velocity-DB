import { render, screen } from '@testing-library/react';
import { Profiler, type ReactNode, StrictMode, Suspense } from 'react';
import { afterEach, describe, expect, it } from 'vite-plus/test';
import { RenderMeasure } from '../../utils/perfMarks';

const pending = new Promise<never>(() => {});
function Content({ blocked = false, children }: { blocked?: boolean; children: ReactNode }) {
  if (blocked) throw pending;
  return <div>{children}</div>;
}

const measures = (target: string) => performance.getEntriesByName(target, 'measure');
const marks = (target: string, boundary: 'start' | 'end') =>
  performance.getEntriesByName(`${target}:${boundary}`, 'mark');

afterEach(() => {
  performance.clearMarks();
  performance.clearMeasures();
});

describe('RenderMeasure', () => {
  it('records one matching timestamp pair and a positive duration enclosing child rendering', () => {
    let childStart = 0;
    let childCommit = 0;
    render(
      <RenderMeasure target="startup">
        <Profiler
          id="child"
          onRender={(_id, _phase, _actual, _base, start, commit) => {
            childStart = start;
            childCommit = commit;
          }}
        >
          <Content>content</Content>
        </Profiler>
      </RenderMeasure>
    );
    expect(screen.getByText('content')).toBeInTheDocument();
    expect(marks('startup', 'start')).toHaveLength(1);
    expect(marks('startup', 'end')).toHaveLength(1);
    expect(measures('startup')).toHaveLength(1);
    const [entry] = measures('startup');
    expect(entry.startTime).toBe(marks('startup', 'start')[0].startTime);
    expect(entry.startTime + entry.duration).toBeCloseTo(marks('startup', 'end')[0].startTime, 5);
    expect(entry.startTime).toBeLessThanOrEqual(childStart);
    expect(entry.startTime + entry.duration).toBeCloseTo(childCommit, 5);
    expect(entry.duration).toBeGreaterThan(0);
  });

  it('measures each mounted instance once in StrictMode, including independent same-name instances', () => {
    const tree = (value: string) => (
      <StrictMode>
        <RenderMeasure target="object-tree">
          <Content>{value}</Content>
        </RenderMeasure>
        <RenderMeasure target="object-tree">
          <Content>other</Content>
        </RenderMeasure>
      </StrictMode>
    );
    const view = render(tree('first'));
    expect(measures('object-tree')).toHaveLength(2);
    const starts = marks('object-tree', 'start');
    const ends = marks('object-tree', 'end');
    expect(starts).toHaveLength(2);
    expect(ends).toHaveLength(2);
    measures('object-tree').forEach((entry, index) => {
      expect(entry.startTime).toBe(starts[index].startTime);
      expect(entry.startTime + entry.duration).toBeCloseTo(ends[index].startTime, 5);
    });
    view.rerender(tree('updated'));
    expect(screen.getByText('updated')).toBeInTheDocument();
    expect(measures('object-tree')).toHaveLength(2);
  });

  it('does not leak marks when the subtree suspends before its first commit', () => {
    const tree = (blocked: boolean) => (
      <Suspense fallback={<div>loading</div>}>
        <RenderMeasure target="sql-editor">
          <Content blocked={blocked}>ready</Content>
        </RenderMeasure>
      </Suspense>
    );
    const view = render(tree(true));
    expect(screen.getByText('loading')).toBeInTheDocument();
    expect(marks('sql-editor', 'start')).toHaveLength(0);
    expect(marks('sql-editor', 'end')).toHaveLength(0);
    expect(measures('sql-editor')).toHaveLength(0);
    view.rerender(tree(false));
    expect(screen.getByText('ready')).toBeInTheDocument();
    expect(measures('sql-editor')).toHaveLength(1);
  });

  it('measures the first eligible committed render only', () => {
    const tree = (count: number, blocked = false) => (
      <Suspense fallback={<div>loading</div>}>
        <RenderMeasure target="er-diagram-50" enabled={count >= 50}>
          <Content blocked={blocked}>{count}</Content>
        </RenderMeasure>
      </Suspense>
    );
    const view = render(tree(49));
    expect(screen.getByText('49')).toBeInTheDocument();
    expect(marks('er-diagram-50', 'start')).toHaveLength(0);
    expect(measures('er-diagram-50')).toHaveLength(0);
    view.rerender(tree(50, true));
    expect(screen.getByText('loading')).toBeInTheDocument();
    expect(marks('er-diagram-50', 'start')).toHaveLength(0);
    expect(measures('er-diagram-50')).toHaveLength(0);
    view.rerender(tree(49));
    expect(screen.getByText('49')).toBeInTheDocument();
    expect(measures('er-diagram-50')).toHaveLength(0);
    view.rerender(tree(50));
    expect(screen.getByText('50')).toBeInTheDocument();
    expect(marks('er-diagram-50', 'start')).toHaveLength(1);
    expect(marks('er-diagram-50', 'end')).toHaveLength(1);
    expect(measures('er-diagram-50')).toHaveLength(1);
    view.rerender(tree(49));
    view.rerender(tree(51));
    expect(screen.getByText('51')).toBeInTheDocument();
    expect(measures('er-diagram-50')).toHaveLength(1);
  });

  it('records a qualifying first mount and measures again only on a new mount', () => {
    const first = render(
      <RenderMeasure target="er-diagram-50" enabled>
        <Content>50</Content>
      </RenderMeasure>
    );
    expect(measures('er-diagram-50')).toHaveLength(1);
    first.unmount();
    render(
      <RenderMeasure target="er-diagram-50" enabled>
        <Content>51</Content>
      </RenderMeasure>
    );
    expect(measures('er-diagram-50')).toHaveLength(2);
  });
});
