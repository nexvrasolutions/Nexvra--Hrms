import { Badge } from "@/components/ui/Display";
import { humanize } from "@/lib/format";
import type { Task, TaskComplexity, TaskPriority } from "@/lib/types";

const STATUS_TONE = {
  PENDING: "amber",
  IN_PROGRESS: "blue",
  PAUSED: "neutral",
  COMPLETED: "green",
  CANCELLED: "neutral",
  OVERDUE: "red",
} as const;

export function TaskStatusBadge({ task }: { task: Pick<Task, "display_status" | "is_paused"> }) {
  return (
    <span className="inline-flex flex-wrap gap-1">
      <Badge tone={STATUS_TONE[task.display_status]}>{humanize(task.display_status)}</Badge>
      {/* A late task can be paused as well; the deadline does not hide that. */}
      {task.is_paused && task.display_status !== "PAUSED" && <Badge>Paused</Badge>}
    </span>
  );
}

const PRIORITY_TONE: Record<TaskPriority, "neutral" | "blue" | "amber" | "red"> = {
  LOW: "neutral",
  MEDIUM: "blue",
  HIGH: "amber",
  URGENT: "red",
};

export function PriorityBadge({ priority }: { priority: TaskPriority }) {
  return <Badge tone={PRIORITY_TONE[priority]}>{humanize(priority)}</Badge>;
}

export const PRIORITIES: TaskPriority[] = ["LOW", "MEDIUM", "HIGH", "URGENT"];

export const COMPLEXITIES: TaskComplexity[] = ["LOW", "MEDIUM", "HIGH"];

export function handleOf(person: { username?: string | null; full_name: string }) {
  return person.username ? `@${person.username}` : person.full_name;
}
