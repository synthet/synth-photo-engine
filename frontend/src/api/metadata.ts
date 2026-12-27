import { api } from './client'

/** One custom metadata entry (`image_metadata_entries`). */
export interface MetadataEntry {
  id: number
  image_id: number
  kind: string
  source: string
  name: string
  version: string
  content: string | null
  content_length: number
  has_data: boolean
  /** Only for a single entry; null in lists. */
  data: Record<string, unknown> | null
  provenance: Record<string, unknown> | null
  embedding_dim: number | null
  created_at: string
  /** Send it back unchanged as `expected_updated_at`; it has more digits than a Date keeps. */
  updated_at: string
}

export type UserEntryKind = 'note' | 'description'

export const metadataApi = {
  list: (imageId: number) =>
    api.get<{ image_id: number; entries: MetadataEntry[] }>(`/images/${imageId}/metadata`),
  get: (entryId: number) => api.get<MetadataEntry>(`/metadata/${entryId}`),
  add: (imageId: number, kind: UserEntryKind, content: string) =>
    api.put<MetadataEntry>(`/images/${imageId}/metadata`, { kind, source: 'user', content }),
  edit: (entryId: number, content: string, updatedAt: string) =>
    api.patch<MetadataEntry>(`/metadata/${entryId}`, { content, expected_updated_at: updatedAt }),
  remove: (entryId: number, updatedAt: string) =>
    api.delete<{ deleted: boolean; id: number }>(
      `/metadata/${entryId}?expected_updated_at=${encodeURIComponent(updatedAt)}`,
    ),
}
