import type { ReactNode } from 'react';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useDeleteTask } from './use-delete-task';
import { tasksKeys } from './use-tasks';

import type { InfiniteData } from '@tanstack/react-query';
import type AgentexSDK from 'agentex';
import type { TaskListResponse } from 'agentex/resources';

const toastError = vi.fn();
vi.mock('@/components/ui/toast', () => ({
  toast: { error: (...args: unknown[]) => toastError(...args) },
}));

function createWrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
  };
}

function pages(...ids: string[][]): InfiniteData<TaskListResponse> {
  return {
    pages: ids.map(page => page.map(id => ({ id }))) as TaskListResponse[],
    pageParams: ids.map((_, i) => i + 1),
  };
}

function ids(data: InfiniteData<TaskListResponse> | undefined) {
  return data?.pages.map(page => page.map(task => task.id));
}

describe('useDeleteTask', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    vi.clearAllMocks();
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
        mutations: { retry: false },
      },
    });
    queryClient.setQueryData(tasksKeys.all, pages(['a', 'b'], ['c']));
    queryClient.setQueryData(tasksKeys.byAgentName('agent-1'), pages(['b']));
    queryClient.setQueryData(tasksKeys.individualById('b'), { id: 'b' });
  });

  it('calls DELETE /tasks/{id} and removes the task from every cached list', async () => {
    const del = vi.fn().mockResolvedValue({ id: 'b', message: 'ok' });
    const agentexClient = { tasks: { delete: del } } as unknown as AgentexSDK;
    const { result } = renderHook(() => useDeleteTask({ agentexClient }), {
      wrapper: createWrapper(queryClient),
    });

    await act(async () => {
      await result.current.mutateAsync('b');
    });

    expect(del).toHaveBeenCalledWith('b');
    expect(ids(queryClient.getQueryData(tasksKeys.all))).toEqual([
      ['a'],
      ['c'],
    ]);
    expect(
      ids(queryClient.getQueryData(tasksKeys.byAgentName('agent-1')))
    ).toEqual([[]]);
    expect(
      queryClient.getQueryData(tasksKeys.individualById('b'))
    ).toBeUndefined();
  });

  it('hides the task before the request finishes', async () => {
    let resolve: (value: unknown) => void = () => {};
    const del = vi.fn(() => new Promise(r => (resolve = r)));
    const agentexClient = { tasks: { delete: del } } as unknown as AgentexSDK;
    const { result } = renderHook(() => useDeleteTask({ agentexClient }), {
      wrapper: createWrapper(queryClient),
    });

    act(() => {
      result.current.mutate('a');
    });

    await waitFor(() =>
      expect(ids(queryClient.getQueryData(tasksKeys.all))).toEqual([
        ['b'],
        ['c'],
      ])
    );
    await act(async () => resolve({ id: 'a', message: 'ok' }));
  });

  it('puts every list back and shows an error when the delete fails', async () => {
    const del = vi.fn().mockRejectedValue(new Error('403 Forbidden'));
    const agentexClient = { tasks: { delete: del } } as unknown as AgentexSDK;
    const { result } = renderHook(() => useDeleteTask({ agentexClient }), {
      wrapper: createWrapper(queryClient),
    });

    await act(async () => {
      await result.current.mutateAsync('b').catch(() => undefined);
    });

    expect(ids(queryClient.getQueryData(tasksKeys.all))).toEqual([
      ['a', 'b'],
      ['c'],
    ]);
    expect(
      ids(queryClient.getQueryData(tasksKeys.byAgentName('agent-1')))
    ).toEqual([['b']]);
    expect(queryClient.getQueryData(tasksKeys.individualById('b'))).toEqual({
      id: 'b',
    });
    expect(toastError).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Could not delete task',
        message: '403 Forbidden',
      })
    );
  });
});
