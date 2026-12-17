import axios from 'axios'

const client = axios.create({ baseURL: import.meta.env.VITE_API_URL ?? 'http://localhost:8000/api/v1' })
client.interceptors.request.use((config) => {
  const token = localStorage.getItem('fintrack_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

export type Transaction = {
  id: string
  type: 'income' | 'expense' | 'sale' | 'purchase' | 'customer_payment' | 'supplier_payment'
  amount: number
  category: string
  description: string
  transaction_date: string
  payment_method: string
  contact_name?: string | null
  is_credit: boolean
}

export type Summary = {
  currency: string
  start: string
  end: string
  income: number
  expenses: number
  profit: number
  receivables: number
  cash_balance: number
  cash_flow_status: 'healthy' | 'warning' | 'critical'
  insights: string[]
  workflow_status: { enabled: boolean; configured_workflows: number }
  trend: { date: string; income: number; expenses: number }[]
  recent: Transaction[]
}

export type Contact = { id: string; name: string; email: string; phone: string; address: string }
export type EventRecord = { id: string; event_type: string; status: string; created_at: string; payload: Record<string, unknown> }
export type SNSWorkflow = { name: string; event_type: string; configured: boolean; enabled: boolean }
export type SNSIntegrationEvent = {
  id: string
  business_id: string
  workflow_name: string
  event_type: string
  payload: Record<string, unknown>
  status: 'pending' | 'triggered' | 'completed' | 'failed'
  execution_reference: string | null
  result_summary: string | null
  error_message: string | null
  idempotency_key: string
  attempt_count: number
  created_at: string
  completed_at: string | null
}
export type SNSIntegrationStatus = {
  status: 'configuration_only' | 'disabled'
  enabled: boolean
  configured_workflows: number
  total_workflows: number
  health_check: 'configuration_only'
  message: string
}
export type Invoice = { id: string; customer_id: string; amount_due: number; due_date: string; created_at: string }

export const api = {
  register: (data: { email: string; password: string; business_name: string; owner_name: string; category: string; currency: string }) => client.post('/auth/register', data),
  login: (data: { email: string; password: string }) => client.post('/auth/login', data),
  me: () => client.get('/auth/me'),
  summary: (start?: string, end?: string) => client.get<Summary>('/dashboard/summary', { params: { start, end } }),
  transactions: (params?: { search?: string; type?: string }) => client.get<Transaction[]>('/transactions', { params }),
  createTransaction: (data: Omit<Transaction, 'id'>) => client.post<Transaction>('/transactions', data),
  updateTransaction: (id: string, data: Omit<Transaction, 'id'>) => client.put<Transaction>(`/transactions/${id}`, data),
  deleteTransaction: (id: string) => client.delete(`/transactions/${id}`),
  customers: () => client.get<Contact[]>('/customers'),
  createCustomer: (data: Omit<Contact, 'id'>) => client.post<Contact>('/customers', data),
  suppliers: () => client.get<Contact[]>('/suppliers'),
  createSupplier: (data: Omit<Contact, 'id'>) => client.post<Contact>('/suppliers', data),
  events: () => client.get<EventRecord[]>('/integrations/events'),
  createEvent: (event_type: string, payload: Record<string, unknown>) => client.post<EventRecord>('/integrations/events', { event_type, payload }),
  snsWorkflows: () => client.get<SNSWorkflow[]>('/integrations/sns/workflows'),
  snsStatus: () => client.get<SNSIntegrationStatus>('/integrations/sns/status'),
  snsEvents: (params?: { workflow?: string; status?: SNSIntegrationEvent['status']; limit?: number; offset?: number }) =>
    client.get<{ items: SNSIntegrationEvent[]; total: number; limit: number; offset: number }>('/integrations/sns/events', { params }),
  snsActivity: (limit = 10) => client.get<SNSIntegrationEvent[]>('/integrations/sns/activity', { params: { limit } }),
  retrySnsEvent: (eventId: string) => client.post<SNSIntegrationEvent>(`/integrations/sns/events/${eventId}/retry`),
  sendPaymentReminder: (invoiceId: string) => client.post<SNSIntegrationEvent>(`/integrations/sns/invoices/${invoiceId}/remind`),
  checkOverdueReminders: (check_date?: string) =>
    client.post<{ checked: number; queued: number; check_date: string }>('/integrations/sns/payment-reminders/check', null, { params: { check_date } }),
  triggerDailySummary: (summary_date?: string) =>
    client.post<SNSIntegrationEvent>('/integrations/sns/daily-summary', null, { params: { summary_date } }),
  triggerWeeklySummary: (week_end?: string) =>
    client.post<SNSIntegrationEvent>('/integrations/sns/weekly-summary', null, { params: { week_end } }),
  triggerMonthlyReport: (year?: number, month?: number) =>
    client.post<SNSIntegrationEvent>('/integrations/sns/monthly-report', null, { params: { year, month } }),
  invoices: () => client.get<Invoice[]>('/invoices'),
  createInvoice: (data: { customer_id: string; amount_due: number; due_date: string }) =>
    client.post<Invoice>('/invoices', data),
  insights: () => client.get<{ configured: boolean; provider: string | null; insights: string[]; message: string }>('/insights'),
}
