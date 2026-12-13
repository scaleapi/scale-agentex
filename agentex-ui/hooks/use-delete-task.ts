import { useMutation, useQueryClient } from '@tanstack/react-query';

import { toast } from '@/components/ui/toast';
import { tasksKeys } from '@/hooks/use-tasks';

import type { InfiniteData, QueryKey } from '@tanstack/react-query';
import type AgentexSDK from 'agentex';
import type { TaskListResponse } from 'agentex/resources';

type TaskPages = InfiniteData<TaskListResponse>;

/**
 * Deletes a task (DELETE /tasks/{task_id}) and removes it from every cached task list.
 *
 * The server marks the task DELETED and stops returning it from list_tasks, so the
 * sidebar can drop it right away. If the request fails, the previous lists are put back.
 *
 * @param agentexClient - AgentexSDK - The SDK client used to delete the task
 * @returns UseMutationResult - call `mutateAsync(taskId)`
 */
export function useDeleteTask({
  agentexClient,
}: {
  agentexClient: AgentexSDK;
}) {
  const queryClient = useQueryClient();

  return useMutation<
    unknown,
    Error,
    string,
    { previous: Array<[QueryKey, TaskPages | undefined]> }
  >({
    mutationFn: taskId => agentexClient.tasks.delete(taskId),
    onMutate: async taskId => {
      await queryClient.cancelQueries({ queryKey: tasksKeys.all });
      const previous = queryClient.getQueriesData<TaskPages>({
        queryKey: tasksKeys.all,
      });
      queryClient.setQueriesData<TaskPages>(
        { queryKey: tasksKeys.all },
        data =>
          data && {
            ...data,
            pages: data.pages.map(page =>
              page.filter(task => task.id !== taskId)
            ),
          }
      );
      return { previous };
    },
    onError: (error, _taskId, context) => {
      for (const [key, data] of context?.previous ?? []) {
        queryClient.setQueryData(key, data);
      }
      toast.error({ title: 'Could not delete task', message: error.message });
    },
    onSuccess: (_result, taskId) => {
      queryClient.removeQueries({
        queryKey: tasksKeys.individualById(taskId),
        exact: true,
      });
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: tasksKeys.all });
    },
  });
}
