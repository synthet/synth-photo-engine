import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, isNotFound, parseApiErrorDetail } from '@/api/client'
import { metadataApi, type MetadataEntry, type UserEntryKind } from '@/api/metadata'
import { useMetadataDraftStore, type MetadataDraft, type MetadataEditing } from '@/stores/metadataDraftStore'
import { Button } from '@/components/ui/button'
import { CollapsibleInspectorSection } from './InspectorPrimitives'
import { RawJson } from './inspectorSections'

const KIND_LABELS: Record<string, string> = {
  note: 'Notes',
  description: 'Descriptions',
  llm_output: 'LLM output',
  model_output: 'Model output',
  embedding: 'Vectors',
  exif: 'EXIF',
  xmp: 'XMP',
}
const KIND_ORDER = Object.keys(KIND_LABELS)
const MAX_CONTENT = 100_000

const NOT_EDITING: MetadataEditing = {}

function isEditable(entry: MetadataEntry): boolean {
  return entry.source === 'user' && (entry.kind === 'note' || entry.kind === 'description')
}

/** The user's description has no name, so there is one per photo; another would answer 409. */
function isOwnDescription(entry: MetadataEntry): boolean {
  return entry.kind === 'description' && isEditable(entry) && entry.name === ''
}

function message(error: unknown): string {
  return error instanceof Error ? parseApiErrorDetail(error.message) : 'Request failed'
}

function groupByKind(entries: MetadataEntry[]): [string, MetadataEntry[]][] {
  const groups = new Map<string, MetadataEntry[]>()
  for (const entry of entries) groups.set(entry.kind, [...(groups.get(entry.kind) ?? []), entry])
  const rank = (kind: string) => (KIND_ORDER.includes(kind) ? KIND_ORDER.indexOf(kind) : KIND_ORDER.length)
  return [...groups].sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
}

export function CustomMetadataSection(props: { imageId: number; collapseAllToken?: number }) {
  // A new key per photo: no state of one photo may reach the next one.
  return <Section key={props.imageId} {...props} />
}

function Section({ imageId, collapseAllToken }: { imageId: number; collapseAllToken?: number }) {
  const queryClient = useQueryClient()
  const queryKey = ['image', imageId, 'metadata']
  const { draft, notice, saving = false } = useMetadataDraftStore((s) => s.editing[imageId]) ?? NOT_EDITING
  const update = useMetadataDraftStore((s) => s.update)

  const list = useQuery({ queryKey, queryFn: () => metadataApi.list(imageId) })
  const entries = list.data?.entries ?? []
  const refresh = () => queryClient.invalidateQueries({ queryKey })

  /** The text stays; the next save replaces `stored`, which the notice shows. */
  const warn = (current: MetadataDraft, stored: MetadataEntry, reason: string) =>
    update(imageId, {
      draft: { ...current, id: stored.id, updatedAt: stored.updated_at },
      notice: `${reason} Your text is still here; saving again replaces this one: ${stored.content ?? ''}`,
    })

  const start = (next: MetadataDraft) => update(imageId, { draft: next, notice: undefined })

  const save = async (current: MetadataDraft) => {
    update(imageId, { saving: true })
    const { id, updatedAt } = current
    try {
      if (id !== undefined && updatedAt !== undefined) await metadataApi.edit(id, current.text, updatedAt)
      else await metadataApi.add(imageId, current.kind, current.text)
      update(imageId, { draft: undefined, notice: undefined })
    } catch (error) {
      const conflict = error instanceof ApiError && error.status === 409
      if (id !== undefined && isNotFound(error)) {
        update(imageId, {
          draft: { kind: current.kind, text: current.text },
          notice: 'This entry was deleted in the meantime. Your text is still here; save it as a new entry.',
        })
      } else if (conflict && id !== undefined) {
        const stored = await metadataApi.get(id).catch(() => undefined)
        if (stored) warn(current, stored, 'This entry was changed in the meantime.')
        else update(imageId, { notice: message(error) })
      } else if (conflict) {
        const now = await metadataApi.list(imageId).catch(() => undefined)
        const stored = now?.entries.find((e) => isOwnDescription(e))
        if (stored) warn(current, stored, 'There is a description already.')
        else update(imageId, { notice: message(error) })
      } else update(imageId, { notice: message(error) })
    }
    update(imageId, { saving: false })
    void refresh()
  }

  /** The outcome of a delete must not hide the conflict warning of a draft that was opened meanwhile. */
  const reportDelete = (notice?: string) => {
    if (!useMetadataDraftStore.getState().editing[imageId]?.draft) update(imageId, { notice })
  }

  const remove = useMutation({
    mutationFn: (entry: MetadataEntry) => metadataApi.remove(entry.id, entry.updated_at),
    onSuccess: () => reportDelete(),
    onError: (error) =>
      reportDelete(
        error instanceof ApiError && error.status === 409
          ? 'Not deleted: this entry was changed in the meantime.'
          : message(error),
      ),
    onSettled: () => void refresh(),
  })

  const hasDescription = entries.some(isOwnDescription)

  const editor = draft && (
    <form
      className="space-y-2"
      onSubmit={(e) => {
        e.preventDefault()
        if (draft.text.trim() && !saving) void save(draft)
      }}
    >
      <textarea
        autoFocus
        aria-label={draft.kind === 'note' ? 'Note text' : 'Description text'}
        value={draft.text}
        maxLength={MAX_CONTENT}
        disabled={saving}
        onChange={(e) => update(imageId, { draft: { ...draft, text: e.target.value } })}
        rows={4}
        className="w-full text-xs p-2 rounded border border-[var(--color-border)] bg-[var(--color-bg-primary)] text-[var(--color-text-primary)]"
      />
      <div className="flex gap-2">
        <Button type="submit" size="xs" variant="primary" loading={saving} disabled={!draft.text.trim()}>
          Save
        </Button>
        <Button
          size="xs"
          type="button"
          disabled={saving}
          onClick={() => update(imageId, { draft: undefined, notice: undefined })}
        >
          Cancel
        </Button>
      </div>
    </form>
  )

  return (
    <CollapsibleInspectorSection
      title="Custom metadata"
      sectionId="custom"
      collapseAllToken={collapseAllToken}
      badge={list.data ? `${entries.length}` : undefined}
    >
      <div className="space-y-3 text-xs text-[var(--color-text-primary)]">
        {notice && (
          <div role="alert" className="text-[var(--color-danger)] whitespace-pre-wrap break-words max-h-48 overflow-auto">
            {notice}
          </div>
        )}
        {list.isLoading && <div className="text-[var(--color-text-muted)]">Loading…</div>}
        {list.isError && <div className="text-[var(--color-danger)]">{message(list.error)}</div>}
        {/* An edit whose entry is no longer listed stays visible here, with its text. */}
        {draft && !entries.some((e) => e.id === draft.id) && editor}
        {!draft && list.data && (
          <div className="flex gap-2">
            <Button size="xs" onClick={() => start({ kind: 'note', text: '' })}>
              Add note
            </Button>
            {!hasDescription && (
              <Button size="xs" onClick={() => start({ kind: 'description', text: '' })}>
                Add description
              </Button>
            )}
          </div>
        )}
        {list.data && entries.length === 0 && (
          <div className="text-[var(--color-text-muted)]">No notes, descriptions or model output for this image.</div>
        )}
        {groupByKind(entries).map(([kind, group]) => (
          <div key={kind} className="space-y-2">
            <h4 className="font-semibold text-[var(--color-text-secondary)]">{KIND_LABELS[kind] ?? kind}</h4>
            {group.map((entry) => (
              <EntryRow
                key={entry.id}
                entry={entry}
                editor={draft?.id === entry.id ? editor : undefined}
                locked={draft !== undefined || remove.isPending}
                onEdit={() =>
                  start({
                    kind: entry.kind as UserEntryKind,
                    text: entry.content ?? '',
                    id: entry.id,
                    updatedAt: entry.updated_at,
                  })
                }
                onDelete={() => remove.mutate(entry)}
              />
            ))}
          </div>
        ))}
      </div>
    </CollapsibleInspectorSection>
  )
}

function EntryRow({
  entry,
  editor,
  locked,
  onEdit,
  onDelete,
}: {
  entry: MetadataEntry
  editor?: React.ReactNode
  /** Another change is open or running. */
  locked: boolean
  onEdit: () => void
  onDelete: () => void
}) {
  const [confirming, setConfirming] = useState(false)
  const editable = isEditable(entry)
  const label = [entry.source, !editable && entry.name, entry.version].filter(Boolean).join(' · ')
  return (
    <div className="border border-[var(--color-border-muted)] rounded p-2 space-y-2">
      <div className="flex items-center gap-2 text-[10px] text-[var(--color-text-muted)] font-mono">
        <span className="truncate" title={label}>{label}</span>
        {entry.embedding_dim != null && <span className="shrink-0">vector {entry.embedding_dim}</span>}
        <span className="ml-auto shrink-0">{new Date(entry.updated_at).toLocaleString()}</span>
      </div>
      {editor ??
        (entry.content && (
          // Plain text on purpose: model output isn't trusted.
          <div className="whitespace-pre-wrap break-words max-h-64 overflow-auto">{entry.content}</div>
        ))}
      {!editable && <EntryDetails entry={entry} />}
      {editable && !editor && (
        <div className="flex items-center gap-2">
          {confirming ? (
            <>
              <span>Delete this text?</span>
              <Button size="xs" variant="danger" disabled={locked} onClick={() => { setConfirming(false); onDelete() }}>
                Delete
              </Button>
              <Button size="xs" onClick={() => setConfirming(false)}>Keep</Button>
            </>
          ) : (
            <>
              <Button size="xs" disabled={locked} onClick={onEdit}>Edit</Button>
              <Button size="xs" variant="ghost" disabled={locked} onClick={() => setConfirming(true)}>Delete…</Button>
            </>
          )}
        </div>
      )}
    </div>
  )
}

/** JSON of one entry, loaded when it is opened: an EXIF dump is about 17 KB. */
function EntryDetails({ entry }: { entry: MetadataEntry }) {
  const [open, setOpen] = useState(false)
  const q = useQuery({
    queryKey: ['image', entry.image_id, 'metadata', entry.id, entry.updated_at],
    queryFn: () => metadataApi.get(entry.id),
    enabled: open,
  })
  return (
    <div>
      <Button size="xs" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {open ? 'Hide' : 'View'} JSON
      </Button>
      {open && q.isLoading && <div className="mt-2 text-[var(--color-text-muted)]">Loading…</div>}
      {open && q.isError && <div className="mt-2 text-[var(--color-danger)]">{message(q.error)}</div>}
      {open && q.data && <RawJson raw={{ data: q.data.data, provenance: q.data.provenance }} />}
    </div>
  )
}
