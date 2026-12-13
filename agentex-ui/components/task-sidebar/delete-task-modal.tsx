import { Loader2 } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { useDeleteTask } from '@/hooks/use-delete-task';

import type AgentexSDK from 'agentex';

export function DeleteTaskModal({
  agentexClient,
  taskId,
  taskName,
  onClose,
  onDeleted,
}: {
  agentexClient: AgentexSDK;
  taskId: string;
  taskName: string;
  onClose: () => void;
  onDeleted?: () => void;
}) {
  const deleteTask = useDeleteTask({ agentexClient });

  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open && !deleteTask.isPending) onClose();
      }}
    >
      <DialogContent showCloseButton={false} aria-describedby={undefined}>
        <DialogTitle className="text-base">Delete task?</DialogTitle>
        <p className="text-muted-foreground text-sm leading-6">
          <span className="font-medium">{taskName}</span> and its messages will
          no longer appear in Agentex. This action cannot be undone.
        </p>
        <div className="flex justify-end gap-2">
          <Button
            variant="outline"
            onClick={onClose}
            disabled={deleteTask.isPending}
          >
            Cancel
          </Button>
          <Button
            variant="destructive"
            disabled={deleteTask.isPending}
            onClick={() => {
              void deleteTask
                .mutateAsync(taskId)
                .then(() => {
                  onClose();
                  onDeleted?.();
                })
                .catch(() => undefined);
            }}
          >
            {deleteTask.isPending && (
              <Loader2 className="size-4 animate-spin" />
            )}
            Delete task
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
