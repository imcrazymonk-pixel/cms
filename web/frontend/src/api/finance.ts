// Finance API uses /admin URLs (not /api prefix) — separate instance
import axios from 'axios'

const adminApi = axios.create({
  baseURL: '',
  headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
})

// Copy auth interceptor from main client
adminApi.interceptors.request.use((config) => {
  const raw = localStorage.getItem('auth-store')
  if (raw) {
    try {
      const parsed = JSON.parse(raw)
      if (parsed.state?.token) {
        config.headers.Authorization = `Bearer ${parsed.state.token}`
      }
    } catch { /* ignore */ }
  }
  return config
})

adminApi.interceptors.response.use(
  (res) => res,
  (error) => {
    if (error.response?.status === 401) {
      localStorage.removeItem('auth-store')
      window.location.href = '/admin/login'
    }
    return Promise.reject(error)
  }
)

export interface Transaction {
  id: number
  date: string
  date_display: string
  month: string
  type: 'income' | 'expense'
  participant: string
  category: string
  amount: number
  description: string
  provider?: string | null
  gross_amount?: number | null
  fee_amount?: number | null
  customer_id?: number | null
  customer_name?: string | null
  customer_telegram_id?: number | null
}

export interface ChartPoint {
  key: string
  label: string
  income: number
  expense: number
  balance: number
}

export interface FinanceData {
  summary: {
    income: number
    expense: number
    balance: number
    count: number
    turnover?: number
    fees?: number
    gross_partial?: boolean
  }
  averages: {
    income: number
    expense: number
    balance: number
    total: number
    avg_days: number
    avg_weeks: number
    avg_months: number
    avg_years: number
    avg_income: { day: number; week: number; month: number; year: number }
    avg_expense: { day: number; week: number; month: number; year: number }
  }
  chart: {
    daily: ChartPoint[]
    weekly: ChartPoint[]
    monthly: ChartPoint[]
    yearly: ChartPoint[]
  }
  categories: { category: string; income: number; expense: number }[]
  transactions: Transaction[]
  pagination: { page: number; per_page: number; total: number; pages: number }
  settings: Record<string, unknown>
  all_months: string[]
  all_categories: string[]
  all_participants: string[]
  anomalies: number[]
}

export interface PaymentPreviewRow {
  record_id: string
  date: string
  type: string
  participant: string
  category: string
  amount: number
  gross?: number
  description: string
  status: 'new' | 'duplicate' | 'skipped'
  method?: string
  method_label?: string
  commission_pct?: number | null
}

export interface PaymentSettings {
  last_sync: string
  last_sync_ok: number
  last_error: string
  auto_sync: number
  days_back: number
  [key: string]: unknown
}

export interface PaymentImportResult {
  success: boolean
  added?: number
  skipped?: number
  new?: number
  error?: string
}

export interface SyncHistoryEntry {
  id: number
  created_at: string
  level: string
  channel: string
  message: string
  category: string
  source: string
  context: {
    provider?: string
    source?: string
    ok?: boolean
    added?: number
    skipped?: number
    new?: number
    error?: string
    duration_ms?: number
    [key: string]: unknown
  } | null
}

export interface SyncProviderStatus {
  provider: string
  configured: boolean
  auto_sync: number
  interval: number
  last_sync: string
  last_sync_ok: number
  last_error: string
  next_run: string | null
  lock_active: boolean
}

function paymentsProvider(base: string) {
  return {
    preview: (body: Record<string, unknown> = {}) =>
      adminApi.post<{ success: boolean; transactions?: PaymentPreviewRow[]; error?: string }>(
        `/admin/finance/api/${base}/preview`, body).then(r => r.data),
    import: (transactions: (PaymentPreviewRow & { include: boolean })[]) =>
      adminApi.post<PaymentImportResult>(`/admin/finance/api/${base}/import`, { transactions }).then(r => r.data),
    sync: () =>
      adminApi.post<PaymentImportResult>(`/admin/finance/api/${base}/sync`, {}).then(r => r.data),
    settings: () =>
      adminApi.get<PaymentSettings>(`/admin/finance/api/${base}/settings`).then(r => r.data),
    saveSettings: (body: Record<string, unknown>) =>
      adminApi.post(`/admin/finance/api/${base}/settings`, body).then(r => r.data),
    history: (limit = 10) =>
      adminApi.get<{ success: boolean; data: SyncHistoryEntry[] }>(`/admin/finance/api/sync/history`, {
        params: { provider: base, limit },
      }).then(r => r.data),
    status: () =>
      adminApi.get<{ success: boolean; providers: SyncProviderStatus[] }>(`/admin/finance/api/sync/status`).then(r => r.data),
  }
}

export interface FinanceQueryParams {
  page?: number
  per_page?: number
  sort?: string
  dir?: string
  month?: string
  type?: string
  category?: string
  participant?: string
  q?: string
  customer_id?: number | string
  date?: string
}

export const financeApi = {
  getData: (params?: FinanceQueryParams) =>
    adminApi.get<FinanceData>('/admin/finance/api/data', { params }).then(r => r.data),

  add: (data: { date: string; type: string; category: string; participant: string; amount: number; description: string }) =>
    adminApi.post('/admin/finance/api/add', data).then(r => r.data),

  edit: (data: { id: number; date: string; type: string; category: string; participant: string; amount: number; description: string }) =>
    adminApi.post('/admin/finance/api/edit', data).then(r => r.data),

  delete: (id: number) =>
    adminApi.post('/admin/finance/api/delete', { id }).then(r => r.data),

  deleteBulk: (ids: number[]) =>
    adminApi.post('/admin/finance/api/delete-bulk', { ids }).then(r => r.data),

  bulkType: (ids: number[], value: string) =>
    adminApi.post('/admin/finance/api/bulk/type', { ids, type: value }).then(r => r.data),

  bulkCategory: (ids: number[], value: string) =>
    adminApi.post('/admin/finance/api/bulk/category', { ids, category: value }).then(r => r.data),

  bulkParticipant: (ids: number[], value: string) =>
    adminApi.post('/admin/finance/api/bulk/participant', { ids, participant: value }).then(r => r.data),

  bulkDescription: (ids: number[], value: string) =>
    adminApi.post('/admin/finance/api/bulk/description', { ids, description: value }).then(r => r.data),

  exportCsv: (params?: Record<string, unknown>) =>
    adminApi.get('/admin/finance/api/export/csv', { params, responseType: 'blob' }).then(r => r.data),

  exportSelected: (ids: number[]) =>
    adminApi.post('/admin/finance/api/export/selected', { ids }, { responseType: 'blob' }).then(r => r.data),

  getSettings: () =>
    adminApi.get('/admin/finance/api/settings').then(r => r.data),

  saveSettings: (data: Record<string, unknown>) =>
    adminApi.post('/admin/finance/api/settings', data).then(r => r.data),

  payments: {
    platega: paymentsProvider('platega'),
    yookassa: paymentsProvider('yookassa'),
  },
}