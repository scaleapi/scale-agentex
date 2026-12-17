import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { TaskButton } from './task-button';

import type { TaskListResponse } from 'agentex/resources';

const del = vi.fn();
const updateParams = vi.fn();
let selectedTaskID: string | null = null;

vi.mock('@/components/providers', () => ({
  useAgentexClient: () => ({ agentexClient: { tasks: { delete: del } } }),
}));
vi.mock('@/hooks/use-safe-search-params', () => ({
  SearchParamKey: {
    TASK_ID: 'task_id',
    AGENT_NAME: 'agent_name',
    VIEW: 'view',
  },
  useSafeSearchParams: () => ({ taskID: selectedTaskID, updateParams }),
}));
vi.mock('@/components/ui/toast', () => ({ toast: { error: vi.fn() } }));

const TASK = {
  id: 'task-1',
  name: 'refund-flow',
  created_at: '2026-12-01T00:00:00Z',
  agents: [{ name: 'support-agent' }],
} as unknown as TaskListResponse.TaskListResponseItem;

function renderButton() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <TaskButton task={TASK} />
    </QueryClientProvider>
  );
}

function openAndConfirm() {
  fireEvent.click(screen.getByRole('button', { name: /^Delete / }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete task' }));
}

describe('TaskButton delete', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    selectedTaskID = null;
    del.mockResolvedValue({ id: 'task-1', message: 'ok' });
  });

  it('asks before deleting and does nothing on cancel', () => {
    renderButton();
    fireEvent.click(screen.getByRole('button', { name: /^Delete / }));
    expect(screen.getByText('Delete task?')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(del).not.toHaveBeenCalled();
    expect(updateParams).not.toHaveBeenCalled();
  });

  it('deletes without selecting the task', async () => {
    renderButton();
    openAndConfirm();
    await waitFor(() => expect(del).toHaveBeenCalledWith('task-1'));
    expect(updateParams).not.toHaveBeenCalled();
  });

  it('clears the open task when the deleted task was selected', async () => {
    selectedTaskID = 'task-1';
    renderButton();
    openAndConfirm();
    await waitFor(() =>
      expect(updateParams).toHaveBeenCalledWith({ task_id: null })
    );
  });

  it('keeps the task open when the delete fails', async () => {
    selectedTaskID = 'task-1';
    del.mockRejectedValue(new Error('boom'));
    renderButton();
    openAndConfirm();
    await waitFor(() => expect(del).toHaveBeenCalled());
    expect(updateParams).not.toHaveBeenCalled();
    expect(screen.getByText('Delete task?')).toBeTruthy();
  });
});
