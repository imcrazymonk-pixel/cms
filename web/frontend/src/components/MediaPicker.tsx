import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import { FileText, Image as ImageIcon, Loader2, Music, RefreshCw, Upload, Video } from 'lucide-react'
import { mediaApi, type MediaItem } from '@/api/media'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { EmptyState } from '@/components/EmptyState'
import { QueryError } from '@/components/QueryError'
import { cn } from '@/lib/utils'
import { toastMutationError } from '@/lib/mutationToast'

const IMAGE_EXT = new Set(['jpg', 'jpeg', 'png', 'webp', 'gif', 'svg'])
const VIDEO_EXT = new Set(['mp4', 'webm', 'mov'])
const AUDIO_EXT = new Set(['mp3', 'ogg', 'wav'])

export interface MediaPickerItem {
  path: string
  url: string
  name: string
  size: number
  mime_type?: string | null
}

export interface MediaPickerProps {
  open: boolean
  onClose: () => void
  onSelect: (item: MediaPickerItem) => void
  /** Расширения без точки; undefined — без фильтра. */
  accept?: string[]
  title?: string
  /** Показывать кнопку загрузки с компьютера (по умолчанию true). */
  allowUpload?: boolean
}

type MediaKind = 'image' | 'video' | 'audio' | 'file'

function extOf(name: string): string {
  const dot = name.lastIndexOf('.')
  return dot >= 0 ? name.slice(dot + 1).toLowerCase() : ''
}

function kindOf(name: string, mime?: string | null): MediaKind {
  const mimeType = (mime || '').toLowerCase()
  if (mimeType.startsWith('image/')) return 'image'
  if (mimeType.startsWith('video/')) return 'video'
  if (mimeType.startsWith('audio/')) return 'audio'
  const ext = extOf(name)
  if (IMAGE_EXT.has(ext)) return 'image'
  if (VIDEO_EXT.has(ext)) return 'video'
  if (AUDIO_EXT.has(ext)) return 'audio'
  return 'file'
}

function formatSize(bytes: number): string {
  if (!bytes) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1048576).toFixed(1)} MB`
}

/** Достаёт массив файлов из ответа `GET /api/media` (с конвертом и без). */
function extractItems(payload: unknown): MediaItem[] {
  const raw = payload as { data?: unknown } | null
  const data: unknown = raw && typeof raw === 'object' && 'data' in raw ? raw.data : payload
  if (Array.isArray(data)) return data as MediaItem[]
  if (data && typeof data === 'object' && Array.isArray((data as { items?: unknown }).items)) {
    return (data as { items: MediaItem[] }).items
  }
  return []
}

/** Достаёт одиночный элемент из ответа `POST /api/media/upload`. */
function extractUploaded(payload: unknown): MediaPickerItem | null {
  const raw = payload as { data?: unknown } | null
  const data = raw && typeof raw === 'object' && 'data' in raw ? raw.data : payload
  const item = Array.isArray(data)
    ? data[0]
    : data && typeof data === 'object' && 'item' in data
      ? (data as { item?: unknown }).item
      : data
  if (!item || typeof item !== 'object') return null
  const candidate = item as Partial<MediaItem> & { url?: string }
  if (typeof candidate.path !== 'string' || !candidate.path) return null
  const name = typeof candidate.name === 'string' && candidate.name
    ? candidate.name
    : candidate.path.split('/').pop() || candidate.path
  return {
    path: candidate.path,
    url: typeof candidate.url === 'string' && candidate.url ? candidate.url : candidate.path,
    name,
    size: typeof candidate.size === 'number' ? candidate.size : 0,
    mime_type: candidate.mime_type ?? null,
  }
}

function MediaThumb({ item }: { item: MediaPickerItem }) {
  const kind = kindOf(item.name, item.mime_type)
  if (kind === 'image') {
    return <img src={item.url} alt={item.name} loading="lazy" className="h-full w-full object-cover" />
  }
  if (kind === 'video') {
    return (
      <div className="relative h-full w-full">
        <video src={item.url} muted preload="metadata" className="h-full w-full object-cover" />
        <span className="absolute inset-0 flex items-center justify-center bg-black/20">
          <Video className="h-5 w-5 text-white/90" />
        </span>
      </div>
    )
  }
  if (kind === 'audio') {
    return <Music className="h-7 w-7 text-primary-300" />
  }
  return <FileText className="h-7 w-7 text-dark-300" />
}

/**
 * Переиспользуемая модалка выбора файла из общей медиатеки.
 *
 * Используется редактором шаблонов и композером чата: грид по `mediaApi.list()`,
 * фильтр по расширениям, загрузка с компьютера через `mediaApi.upload`.
 */
export function MediaPicker({
  open,
  onClose,
  onSelect,
  accept,
  title = 'Медиатека',
  allowUpload = true,
}: MediaPickerProps) {
  const [items, setItems] = useState<MediaItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await mediaApi.list()
      setItems(extractItems(res))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось загрузить медиатеку')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!open) return
    void load()
  }, [open, load])

  const visible = useMemo(() => {
    if (!accept || accept.length === 0) return items
    const allowed = new Set(accept.map((ext) => ext.replace(/^\./, '').toLowerCase()))
    return items.filter((item) => allowed.has(extOf(item.name)))
  }, [items, accept])

  const handlePick = (item: MediaItem) => {
    onSelect({
      path: item.path,
      url: item.url || item.path,
      name: item.name,
      size: item.size ?? 0,
      mime_type: item.mime_type ?? null,
    })
    onClose()
  }

  const handleUpload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return
    setUploading(true)
    try {
      const form = new FormData()
      form.append('file', file)
      const res = await mediaApi.upload(form)
      const uploaded = extractUploaded(res)
      if (!uploaded) throw new Error('Бэкенд не вернул загруженный файл')
      if (!uploaded.size) uploaded.size = file.size
      await load()
      onSelect(uploaded)
      onClose()
    } catch (err) {
      toastMutationError(err, 'Не удалось загрузить файл')
    } finally {
      setUploading(false)
      if (fileInputRef.current) fileInputRef.current.value = ''
    }
  }

  const acceptAttr = accept && accept.length > 0
    ? accept.map((ext) => `.${ext.replace(/^\./, '')}`).join(',')
    : undefined

  return (
    <Dialog open={open} onOpenChange={(value) => { if (!value) onClose() }}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            Выберите файл из медиатеки{allowUpload ? ' или загрузите новый' : ''}.
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-[220px]">
          {loading ? (
            <div className="flex h-[220px] items-center justify-center gap-2 text-sm text-dark-300">
              <Loader2 className="h-5 w-5 animate-spin" /> Загрузка медиатеки…
            </div>
          ) : error ? (
            <QueryError message={error} onRetry={() => void load()} />
          ) : visible.length === 0 ? (
            <EmptyState
              icon={ImageIcon}
              size="md"
              title="Файлов не найдено"
              description={
                accept && accept.length > 0
                  ? 'Нет файлов подходящего типа — загрузите новый с компьютера.'
                  : 'Медиатека пуста — загрузите первый файл.'
              }
            />
          ) : (
            <div className="grid max-h-[55vh] grid-cols-2 gap-2 overflow-y-auto pr-1 sm:grid-cols-3 md:grid-cols-4">
              {visible.map((item) => {
                const kind = kindOf(item.name, item.mime_type)
                return (
                  <button
                    key={item.path}
                    type="button"
                    onClick={() => handlePick(item)}
                    className={cn(
                      'group flex flex-col gap-1.5 rounded-lg border border-[var(--glass-border)] bg-[var(--glass-bg)] p-2 text-left transition-colors',
                      'hover:border-primary-500/40 hover:bg-[var(--glass-bg-hover)]',
                    )}
                    title={item.name}
                  >
                    <div className="flex h-24 w-full items-center justify-center overflow-hidden rounded-md border border-[var(--glass-border)] bg-black/20">
                      <MediaThumb item={item} />
                    </div>
                    <span className="truncate text-xs text-dark-100">{item.name}</span>
                    <span className="flex items-center justify-between gap-1 text-[10px] text-dark-400">
                      <span>{formatSize(item.size ?? 0)}</span>
                      <span className="uppercase">{kind === 'file' ? extOf(item.name) : kind}</span>
                    </span>
                  </button>
                )
              })}
            </div>
          )}
        </div>

        <DialogFooter className="flex-wrap items-center justify-between gap-2 sm:justify-between">
          <div className="flex items-center gap-2">
            {allowUpload && (
              <>
                <input
                  ref={fileInputRef}
                  type="file"
                  className="hidden"
                  accept={acceptAttr}
                  onChange={handleUpload}
                />
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={uploading}
                >
                  {uploading ? (
                    <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />
                  ) : (
                    <Upload className="mr-1.5 h-4 w-4" />
                  )}
                  {uploading ? 'Загрузка…' : 'Загрузить с компьютера'}
                </Button>
              </>
            )}
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => void load()}
              disabled={loading}
              title="Обновить список"
            >
              <RefreshCw className={cn('mr-1.5 h-4 w-4', loading && 'animate-spin')} />
              Обновить
            </Button>
          </div>
          <Button type="button" variant="ghost" size="sm" onClick={onClose}>
            Отмена
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export default MediaPicker
