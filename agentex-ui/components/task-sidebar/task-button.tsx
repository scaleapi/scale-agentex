import { memo, useCallback, useMemo, useState } from 'react';

import { formatDistanceToNow } from 'date-fns';
import { CalendarClock, Trash2 } from 'lucide-react';

import { useAgentexClient } from '@/components/providers';
import { DeleteTaskModal } from '@/components/task-sidebar/delete-task-modal';
import { IconButton } from '@/components/ui/icon-button';
import { ResizableSidebar } from '@/components/ui/resizable-sidebar';
import {
  SearchParamKey,
  useSafeSearchParams,
} from '@/hooks/use-safe-search-params';
import { createTaskName, isScheduledTask } from '@/lib/task-utils';
import { cn } from '@/lib/utils';

import type { TaskListResponse } from 'agentex/resources';

type TaskButtonProps = {
  task: TaskListResponse.TaskListResponseItem;
};

function TaskButtonImpl({ task }: TaskButtonProps) {
  const { agentexClient } = useAgentexClient();
  const { taskID, updateParams } = useSafeSearchParams();
  const [isDeleteOpen, setIsDeleteOpen] = useState(false);
  const taskName = createTaskName(task);
  const scheduledTask = isScheduledTask(task);

  const firstAgentName = useMemo(
    () => task.agents?.[0]?.name ?? null,
    [task.agents]
  );

  const handleTaskSelect = useCallback(
    (taskID: TaskListResponse.TaskListResponseItem['id']) => {
      updateParams({
        [SearchParamKey.TASK_ID]: taskID,
        [SearchParamKey.AGENT_NAME]: firstAgentName,
        [SearchParamKey.VIEW]: null,
      });
    },
    [updateParams, firstAgentName]
  );

  const createdAtString = useMemo(
    () =>
      task.created_at
        ? formatDistanceToNow(new Date(task.created_at), {
            addSuffix: true,
          })
        : 'No date',
    [task.created_at]
  );
  const agentsString = useMemo(() => {
    if (!task.agents || task.agents.length === 0) return 'No agents';

    const firstAgent = task.agents[0];
    if (!firstAgent) return 'No agents';

    if (task.agents.length === 1) {
      return firstAgent.name;
    }

    return `${firstAgent.name} + ${task.agents.length - 1} more`;
  }, [task.agents]);

  const handleDeleted = useCallback(() => {
    if (taskID === task.id) {
      updateParams({ [SearchParamKey.TASK_ID]: null });
    }
  }, [taskID, task.id, updateParams]);

  return (
    <div className="group relative">
      <ResizableSidebar.Button
        onClick={() => handleTaskSelect(task.id)}
        isSelected={taskID === task.id}
        className={cn('flex flex-col gap-1 text-left')}
      >
        <span className="flex w-full items-center gap-1.5 truncate text-sm">
          {scheduledTask && (
            <CalendarClock className="text-muted-foreground size-3.5 shrink-0" />
          )}
          <span className="truncate">{taskName}</span>
        </span>
        <div
          className={cn(
            'text-muted-foreground w-full truncate text-xs',
            (task.agents && task.agents.length > 0) || task.created_at
              ? 'block'
              : 'invisible'
          )}
        >
          {createdAtString}
          {task.agents && task.agents.length > 0 && task.created_at && ' • '}
          {agentsString}
        </div>
      </ResizableSidebar.Button>
      <IconButton
        icon={Trash2}
        iconSize="sm"
        variant="ghost"
        label={`Delete ${taskName}`}
        className="absolute top-1.5 right-1.5 size-7 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 focus-visible:opacity-100"
        onClick={() => setIsDeleteOpen(true)}
      />
      {isDeleteOpen && (
        <DeleteTaskModal
          agentexClient={agentexClient}
          taskId={task.id}
          taskName={taskName}
          onClose={() => setIsDeleteOpen(false)}
          onDeleted={handleDeleted}
        />
      )}
    </div>
  );
}

const TaskButton = memo(TaskButtonImpl);

export { TaskButton };
