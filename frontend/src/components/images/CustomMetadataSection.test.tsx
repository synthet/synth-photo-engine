/** @vitest-environment jsdom */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { metadataApi, type MetadataEntry } from '@/api/metadata'
import { useMetadataDraftStore } from '@/stores/metadataDraftStore'
import { CustomMetadataSection } from './CustomMetadataSection'

vi.mock('@/api/metadata', () => ({
  metadataApi: { list: vi.fn(), get: vi.fn(), add: vi.fn(), edit: vi.fn(), remove: vi.fn() },
}))
const api = vi.mocked(metadataApi)

const T1 = '2026-12-27T10:00:00.123456Z'
const T2 = '2026-12-27T11:00:00.654321Z'

function entry(id: number, overrides: Partial<MetadataEntry> = {}): MetadataEntry {
  return {
    id, image_id: 7, kind: 'note', source: 'user', name: `n${id}`, version: '', content: `text ${id}`,
    content_length: 6, has_data: false, data: null, provenance: null, embedding_dim: null,
    created_at: T1, updated_at: T1, ...overrides,
  }
}

let stored: MetadataEntry[] = []
let imageId = 100

function show(id: number) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const ui = (i: number) => (
    <QueryClientProvider client={client}>
      <CustomMetadataSection imageId={i} />
    </QueryClientProvider>
  )
  const view = render(ui(id))
  return { goTo: (i: number) => view.rerender(ui(i)) }
}

const button = (name: string) => screen.findByRole('button', { name })
const click = async (name: string) => fireEvent.click(await button(name))
const type = (text: string) => fireEvent.change(screen.getByRole('textbox'), { target: { value: text } })

beforeEach(() => {
  imageId += 1 // drafts are kept per photo
  stored = []
  vi.resetAllMocks()
  api.list.mockImplementation(async (id) => ({ image_id: id, entries: [...stored] }))
})
afterEach(cleanup)

describe('CustomMetadataSection', () => {
  it('adds a note', async () => {
    api.add.mockImplementation(async () => (stored = [entry(1, { content: 'hello' })])[0])
    show(imageId)
    await click('Add note')
    expect((await button('Save')).hasAttribute('disabled')).toBe(true)
    type('hello')
    await click('Save')
    expect(await screen.findByText('hello')).toBeTruthy()
    expect(api.add).toHaveBeenCalledWith(imageId, 'note', 'hello')
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('edits with the exact time that was read, and offers only one description', async () => {
    stored = [entry(1, { kind: 'description', name: '' })]
    api.edit.mockResolvedValue(entry(1))
    show(imageId)
    await click('Edit')
    type('better')
    await click('Save')
    await waitFor(() => expect(api.edit).toHaveBeenCalledWith(1, 'better', T1))
    await button('Add note')
    expect(screen.queryByRole('button', { name: 'Add description' })).toBeNull()
  })

  it('deletes only after a second click', async () => {
    stored = [entry(1)]
    api.remove.mockImplementation(async () => { stored = []; return { deleted: true, id: 1 } })
    show(imageId)
    await click('Delete…')
    await click('Keep')
    await click('Delete…')
    expect(api.remove).not.toHaveBeenCalled()
    await click('Delete')
    await waitFor(() => expect(screen.queryByText('text 1')).toBeNull())
    expect(api.remove).toHaveBeenCalledWith(1, T1)
  })

  it('keeps the typed text on a conflict and says that the entry changed', async () => {
    stored = [entry(1)]
    api.edit.mockRejectedValueOnce(new ApiError(409, '{"detail":"changed"}')).mockResolvedValueOnce(entry(1))
    api.get.mockResolvedValue(entry(1, { content: 'from elsewhere', updated_at: T2 }))
    show(imageId)
    await click('Edit')
    type('my text')
    await click('Save')
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('changed in the meantime')
    expect(alert.textContent).toContain('from elsewhere')
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('my text')
    await click('Save')
    await waitFor(() => expect(api.edit).toHaveBeenLastCalledWith(1, 'my text', T2))
  })

  it('keeps the typed text when the entry was deleted elsewhere', async () => {
    stored = [entry(1)]
    api.edit.mockImplementation(async () => { stored = []; throw new ApiError(404, '{"detail":"entry not found"}') })
    show(imageId)
    await click('Edit')
    type('my text')
    await click('Save')
    expect((await screen.findByRole('alert')).textContent).toContain('was deleted')
    await waitFor(() => expect(screen.queryByText('user')).toBeNull())
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('my text')
    await click('Save')
    await waitFor(() => expect(api.add).toHaveBeenCalledWith(imageId, 'note', 'my text'))
  })

  it('keeps unsaved text while another photo is open', async () => {
    const view = show(imageId)
    await click('Add note')
    type('unsaved')
    view.goTo(imageId + 5000)
    await button('Add note')
    expect(screen.queryByRole('textbox')).toBeNull()
    view.goTo(imageId)
    expect((await screen.findByRole('textbox') as HTMLTextAreaElement).value).toBe('unsaved')
  })

  const conflict = () => {
    stored = [entry(1)]
    api.get.mockResolvedValue(entry(1, { content: 'from elsewhere', updated_at: T2 }))
    return new ApiError(409, '{"detail":"changed"}')
  }
  const away = async (view: { goTo: (i: number) => void }) => {
    view.goTo(imageId + 5000)
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  }

  it('still shows the conflict after a step to another photo and back', async () => {
    api.edit.mockRejectedValueOnce(conflict())
    const view = show(imageId)
    await click('Edit')
    type('my text')
    await click('Save')
    await screen.findByRole('alert')
    await away(view)
    view.goTo(imageId)
    expect((await screen.findByRole('alert')).textContent).toContain('from elsewhere')
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('my text')
  })

  it('shows a conflict that arrives while another photo is open', async () => {
    let answer: (error: Error) => void = () => {}
    const error = conflict()
    api.edit.mockImplementationOnce(() => new Promise((_, reject) => { answer = reject }))
    const view = show(imageId)
    await click('Edit')
    type('my text')
    await click('Save')
    await away(view)
    view.goTo(imageId)
    expect((await button('Save')).hasAttribute('disabled')).toBe(true) // still saving: no second request
    await away(view)
    answer(error)
    await waitFor(() => expect(api.get).toHaveBeenCalled())
    view.goTo(imageId)
    expect((await screen.findByRole('alert')).textContent).toContain('from elsewhere')
    expect(api.edit).toHaveBeenCalledTimes(1)
  })

  it('closes the editor when a note was saved while another photo was open', async () => {
    let answer: (saved: MetadataEntry) => void = () => {}
    api.add.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve }))
    const view = show(imageId)
    await click('Add note')
    type('hello')
    await click('Save')
    await away(view)
    view.goTo(imageId)
    stored = [entry(1, { content: 'hello' })]
    answer(stored[0])
    await waitFor(() => expect(screen.queryByRole('textbox')).toBeNull())
    expect(await screen.findByText('hello')).toBeTruthy()
  })

  it('offers to replace a description that was added elsewhere', async () => {
    api.add.mockImplementationOnce(async () => {
      stored = [entry(4, { kind: 'description', name: '', content: 'theirs', updated_at: T2 })]
      throw new ApiError(409, '{"detail":"exists"}')
    })
    api.edit.mockResolvedValue(entry(4))
    show(imageId)
    await click('Add description')
    type('mine')
    await click('Save')
    expect((await screen.findByRole('alert')).textContent).toContain('theirs')
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('mine')
    await click('Save')
    await waitFor(() => expect(api.edit).toHaveBeenCalledWith(4, 'mine', T2))
  })

  it('keeps a conflict warning when a slow delete ends', async () => {
    let answer: (value: { deleted: boolean }) => void = () => {}
    stored = [entry(1), entry(2)]
    api.remove.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve }) as never)
    show(imageId)
    fireEvent.click((await screen.findAllByRole('button', { name: 'Delete…' }))[0])
    await click('Delete')
    await click('Add note')
    act(() => useMetadataDraftStore.getState().update(imageId, { notice: 'changed elsewhere' }))
    stored = [entry(2)]
    answer({ deleted: true })
    await waitFor(() => expect(screen.queryByText('text 1')).toBeNull())
    expect(screen.getByRole('alert').textContent).toContain('changed elsewhere')
  })

  it('shows model text as plain text, read-only, and loads its JSON when opened', async () => {
    const html = '<img src=x onerror=alert(1)> **bold**'
    stored = [entry(1, { kind: 'llm_output', source: 'model-a', name: 'caption', version: '2', content: html, has_data: true })]
    api.get.mockResolvedValue(entry(1, { data: { tag: '<b>owl</b>' }, provenance: { prompt: 'p' } }))
    show(imageId)
    expect(await screen.findByText(html)).toBeTruthy()
    expect(document.querySelector('img, b')).toBeNull()
    expect(screen.getByText('model-a · caption · 2')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Delete…' })).toBeNull()
    expect(api.get).not.toHaveBeenCalled()
    await click('View JSON')
    expect(await screen.findByText(/<b>owl<\/b>/)).toBeTruthy()
    expect(document.querySelector('b')).toBeNull()
  })

  it('treats a note from another source as read-only and groups by kind', async () => {
    stored = [entry(3, { kind: 'zz_custom', source: 'm' }), entry(2, { source: 'model-a' }), entry(1)]
    show(imageId)
    await screen.findByText('text 1')
    expect(screen.getAllByRole('heading', { level: 4 }).map((h) => h.textContent)).toEqual(['Notes', 'zz_custom'])
    expect(screen.getAllByRole('button', { name: 'Edit' })).toHaveLength(1)
    const own = screen.getByText('text 1').parentElement as HTMLElement
    expect(within(own).getByRole('button', { name: 'Edit' })).toBeTruthy()
  })

  it('shows the reason when the list cannot be loaded', async () => {
    api.list.mockRejectedValue(new ApiError(501, '{"detail":"Custom metadata needs PostgreSQL"}'))
    show(imageId)
    expect(await screen.findByText('Custom metadata needs PostgreSQL')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Add note' })).toBeNull()
  })
})
