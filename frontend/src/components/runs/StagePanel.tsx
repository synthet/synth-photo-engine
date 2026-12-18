import { useEffect, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { clsx } from 'clsx'
import {
  AlertTriangle, SkipForward, RefreshCw, ChevronDown, ChevronUp, ChevronLeft, ChevronRight,
  CheckCircle2, XCircle, Clock, Loader2, Circle, Square,
} from 'lucide-react'
import { runsApi } from '@/api/runs'
import { formatToolError } from '@/api/tools'
import { Button } from '@/components/ui/button'
import { StageBadge } from '@/components/ui/badge'
import { Progress } from '@/components/ui/progress'
import { PhaseStatusIcon, getPhaseStatusMeta, normalizePhaseStatus } from '@/components/status/PhaseStatusIcon'
import { STAGE_DISPLAY, STEP_DISPLAY } from '@/types/api'
import type { Stage, Step, WorkItem } from '@/types/api'
import { useWsStore } from '@/stores/wsStore'
import { RUNS_QUERY_ROOT, runDetailQueryKey, runStagesQueryKey } from '@/queryKeys/runs'
import { imageInspectorPath } from '@/utils/routes'

const WORK_ITEMS_PAGE_SIZE = 50

interface StagePanelProps {
  runId: number
  stage: Stage
}

export function StagePanel({ runId, stage }: StagePanelProps) {
  const [showItems, setShowItems] = useState(false)
  const [workItemsPage, setWorkItemsPage] = useState(0)
  const [actionError, setActionError] = useState<string | null>(null)
  const qc = useQueryClient()
  const display = STAGE_DISPLAY[stage.phase_code as keyof typeof STAGE_DISPLAY]
  const liveProgress = useWsStore((s) => s.runProgress[runId])
  const activeLive = liveProgress?.stage === stage.phase_code ? liveProgress : null

  const { data: steps } = useQuery({
    queryKey: ['run-steps', runId, stage.phase_code],
    queryFn: () => runsApi.getSteps(runId, stage.phase_code),
    enabled: stage.state === 'running' || stage.state === 'completed' || stage.state === 'interrupted',
    refetchInterval: stage.state === 'running' ? 3000 : false,
  })

  const { data: workItems } = useQuery({
    queryKey: ['run-work-items', runId, stage.phase_code, workItemsPage],
    queryFn: () =>
      runsApi.getWorkItems(
        runId,
        stage.phase_code,
        workItemsPage * WORK_ITEMS_PAGE_SIZE,
        WORK_ITEMS_PAGE_SIZE,
      ),
    enabled: showItems,
    refetchInterval: showItems && stage.state === 'running' ? 3000 : false,
  })

  useEffect(() => {
    setWorkItemsPage(0)
    setShowItems(false)
    setActionError(null)
  }, [runId, stage.phase_code])

  useEffect(() => {
    if (!workItems) return
    const t = workItems.total
    if (t <= 0) return
    const maxPage = Math.max(0, Math.ceil(t / WORK_ITEMS_PAGE_SIZE) - 1)
    if (workItemsPage > maxPage) setWorkItemsPage(maxPage)
  }, [workItems, workItemsPage])

  // Re-run and Skip can change the run's own status (an ended run is queued again), so
  // refresh the run as well as its stages, and show the API's reason when it refuses.
  const stageAction = {
    onMutate: () => setActionError(null),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: runStagesQueryKey(runId) })
      qc.invalidateQueries({ queryKey: runDetailQueryKey(runId) })
      qc.invalidateQueries({ queryKey: RUNS_QUERY_ROOT })
    },
    onError: (e: unknown) => setActionError(formatToolError(e)),
  }
  const retryMut = useMutation({
    mutationFn: () => runsApi.retryStage(runId, stage.phase_code),
    ...stageAction,
  })
  const skipMut = useMutation({
    mutationFn: () => runsApi.skipStage(runId, stage.phase_code),
    ...stageAction,
  })
  const cancelMut = useMutation({
    mutationFn: () => runsApi.cancel(runId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: runDetailQueryKey(runId) })
      qc.invalidateQueries({ queryKey: runStagesQueryKey(runId) })
      qc.invalidateQueries({ queryKey: RUNS_QUERY_ROOT })
    },
  })

  const done = activeLive?.items_done ?? stage.items_done ?? 0
  const total = activeLive?.items_total ?? stage.items_total ?? 0
  const pct = total > 0 ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : 0
  const throughput = activeLive?.throughput
  const eta = activeLive?.eta_seconds

  return (
    <div className="rounded-md border border-[var(--color-border)] bg-[var(--color-bg-secondary)]">
      {/* Header */}
      <div className="flex items-center gap-3 p-4 border-b border-[var(--color-border-muted)]">
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 mb-0.5">
            <span className="text-sm font-semibold text-[var(--color-text-primary)]">
              {display?.name ?? stage.phase_code}
            </span>
            <StageBadge state={stage.state} />
          </div>
          {display?.description && (
            <p className="text-xs text-[var(--color-text-muted)]">{display.description}</p>
          )}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {stage.state === 'running' && (
            <Button
              size="xs"
              variant="danger"
              onClick={() => cancelMut.mutate()}
              loading={cancelMut.isPending}
            >
              <Square size={14} />
              Stop
            </Button>
          )}
          {(stage.state === 'failed' || stage.state === 'completed' || stage.state === 'interrupted') && (
            <Button
              size="xs"
              variant="secondary"
              onClick={() => retryMut.mutate()}
              loading={retryMut.isPending}
            >
              <RefreshCw size={14} />
              Re-run
            </Button>
          )}
          {(stage.state === 'pending' || stage.state === 'failed' || stage.state === 'interrupted') && (
            <Button
              size="xs"
              variant="ghost"
              onClick={() => skipMut.mutate()}
              loading={skipMut.isPending}
            >
              <SkipForward size={14} />
              Skip
            </Button>
          )}
        </div>
      </div>

      {actionError && (
        <p role="alert" className="px-4 py-2 text-xs text-[var(--color-danger)] border-b border-[var(--color-border-muted)]">
          {actionError}
        </p>
      )}

      {/* Progress (running stage) */}
      {stage.state === 'running' && (
        <div className="px-4 py-3 border-b border-[var(--color-border-muted)]">
          <div className="flex items-center justify-between mb-2 text-xs text-[var(--color-text-secondary)]">
            <span>
              {stage.phase_code === 'maintenance'
                ? `${done}% complete`
                : `${done.toLocaleString()} / ${total.toLocaleString()} work items`}
            </span>
            <span className="flex items-center gap-3">
              {throughput != null && throughput > 0 && (
                <span>{throughput.toFixed(1)} img/s</span>
              )}
              {eta != null && eta > 0 && (
                <span>ETA {formatEta(eta)}</span>
              )}
            </span>
          </div>
          <Progress value={pct} size="md" color="blue" showLabel />
        </div>
      )}

      {/* Steps grid */}
      {steps && steps.length > 0 && (
        <div className="px-4 py-3 border-b border-[var(--color-border-muted)]">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--color-text-muted)] mb-2">Steps</div>
          <div className="flex flex-wrap gap-2">
            {steps.map((step) => (
              <StepChip key={step.step_code} step={step} />
            ))}
          </div>
        </div>
      )}

      {/* Error */}
      {stage.state === 'failed' && stage.error_message && (
        <div className="px-4 py-3 border-b border-[var(--color-border-muted)]">
          <div className="flex items-start gap-2 text-xs text-[var(--color-danger)]">
            <XCircle size={14} className="shrink-0 mt-0.5" />
            <pre className="whitespace-pre-wrap font-mono text-[11px] overflow-auto max-h-24">
              {stage.error_message}
            </pre>
          </div>
        </div>
      )}
      {stage.state === 'interrupted' && (
        <div className="px-4 py-3 border-b border-[var(--color-border-muted)]">
          <div className="flex items-start gap-2 text-xs text-[var(--color-warning)]">
            <AlertTriangle size={14} className="shrink-0 mt-0.5" />
            <span>This stage was in progress when the server stopped (e.g. restart or crash).</span>
          </div>
        </div>
      )}

      {/* Work items toggle */}
      {stage.phase_code !== 'maintenance' && (
        <>
          <button
            className="w-full flex items-center justify-between px-4 py-2.5 text-xs text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-bg-tertiary)] transition-colors"
            onClick={() => {
              setShowItems((v) => {
                if (!v) setWorkItemsPage(0)
                return !v
              })
            }}
          >
            <span>Work Items {total > 0 && `(${total.toLocaleString()})`}</span>
            {showItems ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
          </button>

          {showItems && workItems && (
            <div className="border-t border-[var(--color-border-muted)]">
              {(workItems.total ?? 0) === 0 && total > 0 && (
                <div className="px-4 py-2 text-xs text-[var(--color-warning)] border-b border-[var(--color-border-muted)]">
                  No per-file rows yet. The progress bar can advance from queued work before this table
                  fills—that is normal. Use Run Log below for live file-by-file output; this list appears
                  when per-image status is stored for this run.
                </div>
              )}
              <WorkItemsTable
                items={workItems.items}
                total={workItems.total}
                page={workItemsPage}
                pageSize={WORK_ITEMS_PAGE_SIZE}
                onPageChange={setWorkItemsPage}
              />
            </div>
          )}
        </>
      )}
    </div>
  )
}

function StepChip({ step }: { step: Step }) {
  const name = STEP_DISPLAY[step.step_code] ?? step.step_name
  const pct = step.items_total > 0 ? Math.round((step.items_done / step.items_total) * 100) : 0

  return (
    <div
      className={clsx(
        'flex items-center gap-1.5 rounded px-2.5 py-1.5 text-xs border min-w-[120px]',
        step.status === 'completed' &&
          'bg-[var(--color-success-bg)] border-[var(--color-success-border)] text-[var(--color-success)]',
        step.status === 'running' &&
          'bg-[var(--color-accent-dim)] border-[var(--color-accent)] text-[var(--color-accent-bright)]',
        step.status === 'failed' &&
          'bg-[var(--color-danger-bg)] border-[var(--color-danger-border)] text-[var(--color-danger)]',
        step.status === 'skipped' &&
          'bg-[var(--color-bg-secondary)] border-[var(--color-border-muted)] text-[var(--color-text-muted)]',
        step.status === 'pending' &&
          'bg-[var(--color-bg-secondary)] border-[var(--color-border-muted)] text-[var(--color-text-muted)]',
      )}
    >
      <StepIcon status={step.status} />
      <div className="flex-1 min-w-0">
        <div className="truncate">{name}</div>
        {step.status === 'running' && step.items_total > 0 && (
          <Progress value={pct} size="sm" color="blue" className="mt-1" />
        )}
        {step.throughput_rps != null && step.throughput_rps > 0 && (
          <div className="text-[10px] opacity-75">{step.throughput_rps.toFixed(1)}/s</div>
        )}
      </div>
    </div>
  )
}

function StepIcon({ status }: { status: string }) {
  switch (status) {
    case 'completed':
      return <CheckCircle2 size={14} />
    case 'running':
      return <Loader2 size={14} className="animate-spin" />
    case 'failed':
      return <XCircle size={14} />
    case 'pending':
      return <Clock size={14} />
    default:
      return <Circle size={14} />
  }
}

function WorkItemsTable({
  items,
  total,
  page,
  pageSize,
  onPageChange,
}: {
  items: WorkItem[]
  total: number
  page: number
  pageSize: number
  onPageChange: (page: number) => void
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const canPrev = page > 0
  const canNext = (page + 1) * pageSize < total
  const rangeStart = total === 0 ? 0 : page * pageSize + 1
  const rangeEnd = Math.min((page + 1) * pageSize, total)

  return (
    <div>
      <div className="overflow-auto max-h-64">
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-[var(--color-bg-secondary)]">
            <tr className="text-[var(--color-text-muted)] border-b border-[var(--color-border-muted)]">
              <th className="text-left px-4 py-2 font-medium">File</th>
              <th className="text-left px-4 py-2 font-medium">Status</th>
              <th className="text-left px-4 py-2 font-medium">Details</th>
              <th className="text-right px-4 py-2 font-medium">Duration</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr
                key={item.image_id}
                className="border-b border-[var(--color-border-muted)] hover:bg-[var(--color-bg-tertiary)] transition-colors"
              >
                <td className="px-4 py-1.5 text-[var(--color-text-primary)] truncate max-w-[300px]">
                  <Link
                    to={imageInspectorPath(item.image_id)}
                    className="hover:text-[var(--color-accent-bright)] hover:underline"
                  >
                    {item.filename}
                  </Link>
                </td>
                <td className="px-4 py-1.5">
                  <WorkItemStatus status={item.status} />
                </td>
                <td
                  className="px-4 py-1.5 text-[var(--color-text-secondary)] max-w-[240px] truncate text-left"
                  title={
                    [item.error, item.skip_reason, item.skipped_by ? `by ${item.skipped_by}` : null]
                      .filter(Boolean)
                      .join(' · ') || undefined
                  }
                >
                  {item.error ?? item.skip_reason ?? (item.skipped_by ? `skipped by ${item.skipped_by}` : '—')}
                </td>
                <td className="px-4 py-1.5 text-[var(--color-text-secondary)] text-right">
                  {item.duration_ms != null ? `${(item.duration_ms / 1000).toFixed(2)}s` : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {total > 0 && (
        <div className="flex items-center justify-between gap-2 px-4 py-2.5 border-t border-[var(--color-border-muted)] bg-[var(--color-bg-secondary)] text-[11px] text-[var(--color-text-secondary)]">
          <span className="min-w-0 truncate">
            {rangeStart.toLocaleString()}–{rangeEnd.toLocaleString()} of {total.toLocaleString()}
          </span>
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              className="inline-flex items-center justify-center rounded p-1 text-[var(--color-text-primary)] hover:bg-[var(--color-bg-elevated)] disabled:opacity-40 disabled:pointer-events-none"
              disabled={!canPrev}
              onClick={() => onPageChange(page - 1)}
              aria-label="Previous page"
            >
              <ChevronLeft size={16} strokeWidth={2.25} />
            </button>
            <span className="tabular-nums px-1 min-w-[5.5rem] text-center text-[var(--color-text-primary)]">
              {page + 1} / {totalPages}
            </span>
            <button
              type="button"
              className="inline-flex items-center justify-center rounded p-1 text-[var(--color-text-primary)] hover:bg-[var(--color-bg-elevated)] disabled:opacity-40 disabled:pointer-events-none"
              disabled={!canNext}
              onClick={() => onPageChange(page + 1)}
              aria-label="Next page"
            >
              <ChevronRight size={16} strokeWidth={2.25} />
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

function WorkItemStatus({ status }: { status: string }) {
  const normalized = normalizePhaseStatus(status)
  const { colorClass } = getPhaseStatusMeta(status)
  const labels: Record<string, string> = {
    completed: 'Done',
    running: 'Running',
    failed: 'Failed',
    skipped: 'Skipped',
    pending: 'Waiting',
    queued: 'Queued',
    partial: 'Partial',
  }
  const label = labels[normalized] ?? normalized.replace('_', ' ')

  return (
    <span className={clsx('inline-flex items-center gap-1 font-medium', colorClass)}>
      <PhaseStatusIcon status={status} size={14} animated />
      {label}
    </span>
  )
}

function formatEta(sec: number): string {
  if (sec < 60) return `${Math.round(sec)}s`
  return `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`
}
