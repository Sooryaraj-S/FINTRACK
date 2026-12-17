import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Activity, ArrowDownLeft, ArrowLeftRight, ArrowUpRight, BarChart3, Bell, BriefcaseBusiness, Check, ChevronDown, CircleHelp, CreditCard, FileDown, FileText, LayoutDashboard, LogOut, Menu, Moon, Plus, Search, Settings, Sun, Tag, Users, Wallet, X } from 'lucide-react'
import { api, type Contact, type SNSIntegrationEvent, type SNSIntegrationStatus, type Summary, type Transaction } from './services/api'
import './App.css'

type SessionUser = { email: string; business: { name: string; owner_name: string; currency: string } }
const today = () => new Date().toISOString().slice(0, 10)
const monthStart = () => `${today().slice(0, 7)}-01`
const dateString = (value: Date) => new Date(value.getTime() - value.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
const messageFrom = (error: unknown) => {
  if (typeof error === 'object' && error && 'response' in error) return (error as { response?: { data?: { detail?: string } } }).response?.data?.detail ?? 'The request could not be completed.'
  return 'Could not reach the API. Check that the backend is running.'
}
const formatMoney = (value: number, currency = 'USD') => new Intl.NumberFormat(undefined, { style: 'currency', currency, maximumFractionDigits: 0 }).format(value)
const typeLabel: Record<Transaction['type'], string> = { income: 'Income', expense: 'Expense', sale: 'Sale', purchase: 'Purchase', customer_payment: 'Customer payment', supplier_payment: 'Supplier payment' }

function App() {
  const [user, setUser] = useState<SessionUser | null>(null)
  const [checking, setChecking] = useState(Boolean(localStorage.getItem('fintrack_token')))
  useEffect(() => {
    if (!localStorage.getItem('fintrack_token')) return
    api.me().then(({ data }) => setUser(data)).catch(() => localStorage.removeItem('fintrack_token')).finally(() => setChecking(false))
  }, [])
  if (checking) return <div className="screen-state">Opening your workspace…</div>
  return <BrowserRouter>{user ? <Workspace user={user} onLogout={() => { localStorage.removeItem('fintrack_token'); setUser(null) }} /> : <Auth onAuthenticated={setUser} />}</BrowserRouter>
}

function Auth({ onAuthenticated }: { onAuthenticated: (user: SessionUser) => void }) {
  const [registering, setRegistering] = useState(false); const [error, setError] = useState(''); const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(''); setBusy(true)
    const fields = Object.fromEntries(new FormData(event.currentTarget).entries()) as Record<string, string>
    try {
      const { data } = registering ? await api.register({ email: fields.email, password: fields.password, business_name: fields.business_name, owner_name: fields.owner_name, category: fields.category, currency: fields.currency }) : await api.login({ email: fields.email, password: fields.password })
      localStorage.setItem('fintrack_token', data.access_token); onAuthenticated(data.user)
    } catch (requestError) { setError(messageFrom(requestError)) } finally { setBusy(false) }
  }
  return <main className="auth-shell"><aside className="auth-aside"><div className="brand"><span className="brand-mark"><Activity size={20} /></span><span>fintrack<span className="brand-dot">.</span></span></div><div className="auth-story"><span className="eyebrow">A clearer view of your business</span><h1>Know where your business stands.</h1><p>Bring daily numbers into focus. Track what came in, what went out, and what needs your attention.</p><div className="story-rule" /><span className="story-caption">Financial clarity, built for the people building something.</span></div><span className="aside-foot">PRIVATE WORKSPACE · BUSINESS DATA STAYS YOURS</span></aside>
    <section className="auth-main"><div className="auth-form-wrap"><span className="eyebrow">{registering ? 'Start your workspace' : 'Welcome back'}</span><h2>{registering ? 'Create your account' : 'Sign in to FinTrack'}</h2><p className="muted">{registering ? 'Set up your business workspace in a minute.' : 'Your business numbers, all in one place.'}</p><form className="form-stack" onSubmit={submit}>{registering && <><label>Business name<input name="business_name" autoComplete="organization" required minLength={2} placeholder="e.g. Northline Goods" /></label><div className="form-row"><label>Your name<input name="owner_name" autoComplete="name" required minLength={2} placeholder="Full name" /></label><label>Business type<select name="category"><option>Retail</option><option>Food & beverage</option><option>Services</option><option>Wholesale</option><option>Other</option></select></label></div></>}<label>Email address<input name="email" type="email" required autoComplete="email" placeholder="you@business.com" /></label><label>Password<input name="password" type="password" required minLength={registering ? 10 : 1} autoComplete={registering ? 'new-password' : 'current-password'} placeholder={registering ? 'At least 10 characters' : 'Your password'} /></label>{registering && <label>Business currency<select name="currency"><option value="USD">USD · US Dollar</option><option value="CAD">CAD · Canadian Dollar</option><option value="GBP">GBP · British Pound</option><option value="EUR">EUR · Euro</option><option value="INR">INR · Indian Rupee</option><option value="AUD">AUD · Australian Dollar</option></select></label>}{error && <div className="inline-error" role="alert">{error}</div>}<button className="button button-primary full-button" disabled={busy}>{busy ? 'Please wait…' : registering ? 'Create workspace' : 'Sign in'}<ArrowUpRight size={16} /></button></form><p className="auth-switch">{registering ? 'Already have a workspace?' : 'New to FinTrack?'} <button onClick={() => { setRegistering(!registering); setError('') }}>{registering ? 'Sign in' : 'Create an account'}</button></p><p className="auth-legal">By continuing, you agree to keep your financial records accurate. FinTrack is a management tool, not tax or accounting advice.</p></div></section></main>
}

const navigation = [{ label: 'Overview', path: '/', icon: LayoutDashboard }, { label: 'Transactions', path: '/transactions', icon: ArrowLeftRight }, { label: 'Customers', path: '/customers', icon: Users }, { label: 'Suppliers', path: '/suppliers', icon: BriefcaseBusiness }, { label: 'Reports', path: '/reports', icon: BarChart3 }]

function Workspace({ user, onLogout }: { user: SessionUser; onLogout: () => void }) {
  const [dark, setDark] = useState(false); const [mobileOpen, setMobileOpen] = useState(false); const location = useLocation()
  const title = navigation.find((item) => item.path === location.pathname)?.label ?? (location.pathname.startsWith('/integrations') ? 'Integrations' : 'Settings')
  return <div className={`app-shell ${dark ? 'theme-dark' : ''}`}><aside className={`sidebar ${mobileOpen ? 'sidebar-open' : ''}`}><div className="brand"><span className="brand-mark"><Activity size={20} /></span><span>fintrack<span className="brand-dot">.</span></span><button className="mobile-close icon-button" aria-label="Close menu" onClick={() => setMobileOpen(false)}><X size={18} /></button></div><div className="business-switch"><div className="business-avatar">{user.business.name.slice(0, 1).toUpperCase()}</div><div className="business-label"><strong>{user.business.name}</strong><span>Business workspace</span></div><ChevronDown size={15} /></div><div className="nav-caption">WORKSPACE</div><nav className="side-nav">{navigation.map(({ label, path, icon: Icon }) => <NavLink key={path} to={path} end={path === '/'} onClick={() => setMobileOpen(false)} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}><Icon size={18} /><span>{label}</span></NavLink>)}<div className="nav-caption nav-caption-spaced">MANAGE</div><NavLink to="/integrations" className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}><Activity size={18} /><span>Integrations</span><span className="status-dot" /></NavLink><NavLink to="/settings" className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}><Settings size={18} /><span>Settings</span></NavLink></nav><div className="sidebar-bottom"><div className="help-box"><span className="help-icon"><CircleHelp size={17} /></span><div><strong>Need a hand?</strong><span>View quick guide</span></div><ArrowUpRight size={14} /></div><div className="profile-row"><div className="profile-avatar">{user.business.owner_name.slice(0, 1).toUpperCase()}</div><div className="profile-text"><strong>{user.business.owner_name}</strong><span>{user.email}</span></div><button title="Sign out" className="icon-button logout-button" onClick={onLogout}><LogOut size={17} /></button></div></div></aside>{mobileOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMobileOpen(false)} />}<main className="main-shell"><header className="topbar"><div className="topbar-left"><button className="mobile-menu icon-button" aria-label="Open menu" onClick={() => setMobileOpen(true)}><Menu size={19} /></button><div className="breadcrumbs">Workspace <span>/</span> <strong>{title}</strong></div></div><div className="topbar-actions"><span className="period-label">{new Date().toLocaleDateString(undefined, { month: 'long', year: 'numeric' })}</span><button className="icon-button" aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'} onClick={() => setDark(!dark)}>{dark ? <Sun size={18} /> : <Moon size={18} />}</button><button className="icon-button notification-button" aria-label="Notifications"><Bell size={18} /><i /></button><div className="top-avatar">{user.business.owner_name.slice(0, 1).toUpperCase()}</div></div></header><Routes><Route path="/" element={<Dashboard currency={user.business.currency} />} /><Route path="/transactions" element={<Transactions currency={user.business.currency} />} /><Route path="/customers" element={<ContactsPage kind="customers" />} /><Route path="/suppliers" element={<ContactsPage kind="suppliers" />} /><Route path="/reports" element={<Reports currency={user.business.currency} />} /><Route path="/integrations" element={<Integrations />} /><Route path="/settings" element={<SettingsPage user={user} />} /><Route path="*" element={<Navigate to="/" replace />} /></Routes></main></div>
}

function PageHeading({ kicker, title, action }: { kicker: string; title: string; action?: React.ReactNode }) { return <div className="page-heading"><div><div className="eyebrow">{kicker}</div><h1>{title}</h1></div>{action}</div> }

function Dashboard({ currency }: { currency: string }) {
  const [period, setPeriod] = useState('month')
  const [summary, setSummary] = useState<Summary | null>(null)
  const [error, setError] = useState('')
  const [referenceDate] = useState(() => new Date())
  const range = useMemo(() => {
    const end = dateString(referenceDate)
    const start = period === 'week'
      ? dateString(new Date(referenceDate.getFullYear(), referenceDate.getMonth(), referenceDate.getDate() - 6))
      : period === 'today' ? end
        : period === 'last' ? dateString(new Date(referenceDate.getFullYear(), referenceDate.getMonth() - 1, 1))
          : dateString(new Date(referenceDate.getFullYear(), referenceDate.getMonth(), 1))
    return { start, end }
  }, [period, referenceDate])
  async function loadSummary() {
    try {
      const { data } = await api.summary(range.start, range.end)
      setSummary(data)
      setError('')
    } catch (requestError) {
      setError(messageFrom(requestError))
    }
  }
  useEffect(() => { void loadSummary() }, [range])
  const metrics = summary ? [
    { label: 'Total income', value: summary.income, icon: ArrowDownLeft, kind: 'positive', note: 'Recognized revenue' },
    { label: 'Total expenses', value: summary.expenses, icon: ArrowUpRight, kind: 'negative', note: 'Operating outflow' },
    { label: 'Net profit', value: summary.profit, icon: Wallet, kind: 'neutral', note: 'Income less expenses' },
    { label: 'Net cash movement', value: summary.cash_balance, icon: CreditCard, kind: 'neutral', note: 'Recorded cash in less out' },
  ] : []
  return <div className="page-content">
    <PageHeading kicker="YOUR BUSINESS AT A GLANCE" title="Good morning" action={<div className="heading-actions"><select aria-label="Dashboard period" value={period} onChange={(e) => setPeriod(e.target.value)}><option value="today">Today</option><option value="week">This week</option><option value="month">This month</option><option value="last">Last month</option></select><NavLink className="button button-primary" to="/transactions"><Plus size={16} /> Add transaction</NavLink></div>} />
    {error && <div className="error-banner" role="alert">{error} <button className="text-button" onClick={() => void loadSummary()}>Retry</button></div>}
    {summary && <section className={`financial-health ${summary.cash_flow_status}`} aria-live="polite">
      <div><span className="eyebrow">FINANCIAL HEALTH · RECORDED CASH FLOW</span><strong>{summary.cash_flow_status === 'healthy' ? 'Healthy' : summary.cash_flow_status === 'warning' ? 'Needs attention' : 'Critical'}</strong><span>Cash flow status for {summary.start} to {summary.end}</span></div>
      <span className="workflow-indicator">{summary.workflow_status.enabled ? 'Automation enabled' : 'Automation off'} · {summary.workflow_status.configured_workflows} workflows configured</span>
    </section>}
    <div className="metric-grid">{metrics.length ? metrics.map(({ label, value, icon: Icon, kind, note }) => <article className="metric-card" key={label}><div className="metric-top"><span>{label}</span><span className={`metric-icon ${kind}`}><Icon size={17} /></span></div><strong className="metric-value">{formatMoney(value, currency)}</strong><span className="metric-note">{note}</span></article>) : Array.from({ length: 4 }, (_, i) => <div className="metric-card skeleton" key={i} />)}</div>
    <div className="dashboard-grid"><section className="panel chart-panel"><div className="panel-heading"><div><h2>Income & expenses</h2><p>Daily totals for the selected period</p></div><div className="chart-legend"><span><i className="legend-income" /> Income</span><span><i className="legend-expense" /> Expenses</span></div></div>{summary?.trend.length ? <div className="chart-area"><ResponsiveContainer width="100%" height="100%"><AreaChart data={summary.trend} margin={{ top: 8, right: 4, left: -20, bottom: 0 }}><defs><linearGradient id="incomeFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#287c68" stopOpacity={0.18} /><stop offset="95%" stopColor="#287c68" stopOpacity={0} /></linearGradient><linearGradient id="expenseFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#d9815b" stopOpacity={0.12} /><stop offset="95%" stopColor="#d9815b" stopOpacity={0} /></linearGradient></defs><CartesianGrid strokeDasharray="3 4" vertical={false} stroke="var(--grid)" /><XAxis dataKey="date" tickFormatter={(value: string) => value.slice(5)} tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 11 }} /><YAxis tickLine={false} axisLine={false} tick={{ fill: 'var(--muted)', fontSize: 11 }} tickFormatter={(value: number) => value >= 1000 ? `${(value / 1000).toFixed(0)}k` : String(value)} /><Tooltip formatter={(value) => formatMoney(Number(value), currency)} labelFormatter={(value) => `Date: ${value}`} contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 6, color: 'var(--text)' }} /><Area type="monotone" dataKey="income" stroke="#287c68" strokeWidth={2} fill="url(#incomeFill)" /><Area type="monotone" dataKey="expenses" stroke="#d9815b" strokeWidth={2} fill="url(#expenseFill)" /></AreaChart></ResponsiveContainer></div> : <EmptyState title="No activity in this period" detail="Add a transaction to see your daily cash picture." />}</section>
      <section className="panel snapshot-panel"><div className="panel-heading"><div><h2>Receivables</h2><p>Outstanding credit sales</p></div><span className="snapshot-icon"><Users size={17} /></span></div><div className="receivable-amount">{summary ? formatMoney(summary.receivables, currency) : '—'}</div><span className="snapshot-sub">Based on recorded credit sales and payments</span><div className="snapshot-rule" /><div className="snapshot-row"><span>Net cash movement</span><strong>{summary ? formatMoney(summary.cash_balance, currency) : '—'}</strong></div><div className="snapshot-row"><span>Reporting period</span><strong>{summary ? `${summary.start.slice(5)} – ${summary.end.slice(5)}` : '—'}</strong></div><NavLink to="/customers" className="subtle-link">View customers <ArrowUpRight size={14} /></NavLink></section></div>
    <section className="panel insights-panel"><div className="panel-heading"><div><h2>Financial insights</h2><p>Rule-based observations calculated from your recorded transactions</p></div><Activity size={18} /></div>{summary?.insights.length ? <ul>{summary.insights.map((insight) => <li key={insight}>{insight}</li>)}</ul> : <EmptyState title="Analysis is loading" detail="Insights will appear when transaction data is available." />}</section>
    <section className="panel table-panel"><div className="panel-heading"><div><h2>Recent transactions</h2><p>Latest activity recorded in your workspace</p></div><NavLink to="/transactions" className="subtle-link">View all <ArrowUpRight size={14} /></NavLink></div>{summary?.recent.length ? <TransactionTable rows={summary.recent} currency={currency} /> : <EmptyState title="Nothing recorded yet" detail="Your recent transactions will appear here." />}</section>
    <p className="accounting-note">FinTrack provides a simplified management view and is not a substitute for professional accounting or tax advice. Net cash movement is not an account balance.</p>
  </div>
}

function EmptyState({ title, detail }: { title: string; detail: string }) { return <div className="empty-state"><span className="empty-mark"><FileText size={19} /></span><strong>{title}</strong><p>{detail}</p></div> }
function TransactionTable({ rows, currency, onEdit, onDelete }: { rows: Transaction[]; currency: string; onEdit?: (row: Transaction) => void; onDelete?: (row: Transaction) => void }) { return <div className="table-scroll"><table><thead><tr><th>Transaction</th><th>Category</th><th>Date</th><th>Payment</th><th className="right">Amount</th>{(onEdit || onDelete) && <th aria-label="Actions" />}</tr></thead><tbody>{rows.map((row) => <tr key={row.id}><td><div className="transaction-name"><span className={`type-icon ${row.type.includes('expense') || row.type === 'purchase' || row.type === 'supplier_payment' ? 'out' : 'in'}`}>{row.type.includes('expense') || row.type === 'purchase' || row.type === 'supplier_payment' ? <ArrowUpRight size={15} /> : <ArrowDownLeft size={15} />}</span><div><strong>{row.description || row.category}</strong><span>{typeLabel[row.type]}{row.contact_name ? ` · ${row.contact_name}` : ''}</span></div></div></td><td><span className="category-tag">{row.category}</span></td><td className="date-cell">{new Date(`${row.transaction_date}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}</td><td className="date-cell">{row.is_credit ? 'Credit' : row.payment_method}</td><td className={`right amount-cell ${row.type === 'expense' || row.type === 'purchase' || row.type === 'supplier_payment' ? 'amount-out' : ''}`}>{row.type === 'expense' || row.type === 'purchase' || row.type === 'supplier_payment' ? '−' : '+'}{formatMoney(row.amount, currency)}</td>{(onEdit || onDelete) && <td className="row-actions">{onEdit && <button className="small-action" onClick={() => onEdit(row)}>Edit</button>}{onDelete && <button className="small-action danger-text" onClick={() => onDelete(row)}>Delete</button>}</td>}</tr>)}</tbody></table></div> }

const blankTransaction = () => ({ type: 'income' as Transaction['type'], amount: '', category: '', description: '', transaction_date: today(), payment_method: 'Cash', contact_name: '', notes: '', is_credit: false })
function Transactions({ currency }: { currency: string }) {
  const [rows, setRows] = useState<Transaction[]>([]); const [query, setQuery] = useState(''); const [kind, setKind] = useState(''); const [modal, setModal] = useState(false); const [editing, setEditing] = useState<Transaction | null>(null); const [form, setForm] = useState(blankTransaction()); const [error, setError] = useState(''); const [busy, setBusy] = useState(false)
  async function load() { try { const { data } = await api.transactions({ search: query || undefined, type: kind || undefined }); setRows(data); setError('') } catch (e) { setError(messageFrom(e)) } }
  useEffect(() => { let active = true; api.transactions({ search: query || undefined, type: kind || undefined }).then(({ data }) => { if (active) { setRows(data); setError('') } }).catch((e) => { if (active) setError(messageFrom(e)) }); return () => { active = false } }, [query, kind])
  function openForm(row?: Transaction) { setEditing(row ?? null); setForm(row ? { ...row, amount: String(row.amount), contact_name: row.contact_name ?? '', notes: '' } : blankTransaction()); setModal(true) }
  async function save(event: FormEvent<HTMLFormElement>) { event.preventDefault(); setBusy(true); setError(''); const payload = { ...form, amount: Number(form.amount), contact_name: form.contact_name || null, is_credit: form.is_credit }; try { if (editing) await api.updateTransaction(editing.id, payload); else await api.createTransaction(payload); setModal(false); await load() } catch (e) { setError(messageFrom(e)) } finally { setBusy(false) } }
  async function remove(row: Transaction) { if (!window.confirm(`Delete “${row.description || row.category}”? This cannot be undone.`)) return; try { await api.deleteTransaction(row.id); await load() } catch (e) { setError(messageFrom(e)) } }
  function exportRows() { downloadCsv(['Date,Type,Description,Category,Amount,Payment method,Contact', ...rows.map((r) => [r.transaction_date, typeLabel[r.type], r.description, r.category, r.amount, r.payment_method, r.contact_name ?? ''].map((cell) => `"${String(cell).replaceAll('"', '""')}"`).join(','))].join('\n'), 'fintrack-transactions.csv') }
  return <div className="page-content"><PageHeading kicker="MONEY IN, MONEY OUT" title="Transactions" action={<button className="button button-primary" onClick={() => openForm()}><Plus size={16} /> Add transaction</button>} />{error && <div className="error-banner" role="alert">{error}</div>}<section className="panel table-panel transaction-list-panel"><div className="list-toolbar"><div className="search-box"><Search size={16} /><input placeholder="Search transactions" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search transactions" /></div><select value={kind} aria-label="Filter by transaction type" onChange={(e) => setKind(e.target.value)}><option value="">All types</option>{Object.entries(typeLabel).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select><button className="button button-secondary" onClick={exportRows}><FileDown size={16} /> Export CSV</button></div>{rows.length ? <TransactionTable rows={rows} currency={currency} onEdit={openForm} onDelete={remove} /> : <EmptyState title="No matching transactions" detail={query || kind ? 'Try adjusting your search or filters.' : 'Add your first transaction to start tracking activity.'} />}</section>{modal && <Modal title={editing ? 'Edit transaction' : 'Add transaction'} onClose={() => setModal(false)}><form className="form-stack modal-form" onSubmit={save}><label>Type<select value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value as Transaction['type'] })}>{Object.entries(typeLabel).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><div className="form-row"><label>Amount ({currency})<input type="number" min="0.01" step="0.01" required value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></label><label>Date<input type="date" required value={form.transaction_date} onChange={(e) => setForm({ ...form, transaction_date: e.target.value })} /></label></div><div className="form-row"><label>Category<input required maxLength={100} value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} placeholder="e.g. Services" /></label><label>Payment method<select value={form.payment_method} onChange={(e) => setForm({ ...form, payment_method: e.target.value })}><option>Cash</option><option>Card</option><option>Bank transfer</option><option>Cheque</option><option>Other</option></select></label></div><label>Description<input maxLength={240} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder="What was this transaction for?" /></label><label>Customer or supplier<input maxLength={160} value={form.contact_name} onChange={(e) => setForm({ ...form, contact_name: e.target.value })} placeholder="Optional" /></label><label className="check-row"><input type="checkbox" checked={form.is_credit} onChange={(e) => setForm({ ...form, is_credit: e.target.checked })} /> This is a credit transaction</label>{error && <div className="inline-error">{error}</div>}<div className="modal-actions"><button type="button" className="button button-secondary" onClick={() => setModal(false)}>Cancel</button><button className="button button-primary" disabled={busy}>{busy ? 'Saving…' : editing ? 'Save changes' : 'Save transaction'}</button></div></form></Modal>}</div>
}

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) { return <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}><section className="modal" role="dialog" aria-modal="true" aria-label={title}><div className="modal-heading"><h2>{title}</h2><button className="icon-button" aria-label="Close dialog" onClick={onClose}><X size={18} /></button></div>{children}</section></div> }

function ContactsPage({ kind }: { kind: 'customers' | 'suppliers' }) {
  const customers = kind === 'customers'; const [items, setItems] = useState<Contact[]>([]); const [modal, setModal] = useState(false); const [error, setError] = useState(''); const [busy, setBusy] = useState(false); const heading = customers ? 'Customers' : 'Suppliers'
  async function load() { try { const { data } = customers ? await api.customers() : await api.suppliers(); setItems(data); setError('') } catch (e) { setError(messageFrom(e)) } }
  useEffect(() => { let active = true; const request = customers ? api.customers() : api.suppliers(); request.then(({ data }) => { if (active) { setItems(data); setError('') } }).catch((e) => { if (active) setError(messageFrom(e)) }); return () => { active = false } }, [kind, customers])
  async function save(event: FormEvent<HTMLFormElement>) { event.preventDefault(); setBusy(true); const fields = Object.fromEntries(new FormData(event.currentTarget).entries()) as Record<string, string>; try { if (customers) await api.createCustomer(fields as Omit<Contact, 'id'>); else await api.createSupplier(fields as Omit<Contact, 'id'>); setModal(false); await load() } catch (e) { setError(messageFrom(e)) } finally { setBusy(false) } }
  return <div className="page-content"><PageHeading kicker="PEOPLE YOU DO BUSINESS WITH" title={heading} action={<button className="button button-primary" onClick={() => setModal(true)}><Plus size={16} /> Add {customers ? 'customer' : 'supplier'}</button>} />{error && <div className="error-banner" role="alert">{error}</div>}<section className="panel table-panel"><div className="panel-heading"><div><h2>All {heading.toLowerCase()}</h2><p>{items.length} {items.length === 1 ? 'record' : 'records'} in your workspace</p></div></div>{items.length ? <div className="table-scroll"><table><thead><tr><th>Name</th><th>Email</th><th>Phone</th><th>Address</th></tr></thead><tbody>{items.map((item) => <tr key={item.id}><td><div className="contact-name"><span>{item.name.slice(0, 1).toUpperCase()}</span><strong>{item.name}</strong></div></td><td>{item.email || '—'}</td><td>{item.phone || '—'}</td><td>{item.address || '—'}</td></tr>)}</tbody></table></div> : <EmptyState title={`No ${heading.toLowerCase()} yet`} detail={`Add a ${customers ? 'customer' : 'supplier'} to keep their details in one place.`} />}</section>{modal && <Modal title={`Add ${customers ? 'customer' : 'supplier'}`} onClose={() => setModal(false)}><form className="form-stack modal-form" onSubmit={save}><label>Name<input name="name" required minLength={1} maxLength={160} /></label><label>Email<input name="email" type="email" maxLength={255} /></label><label>Phone<input name="phone" maxLength={40} /></label><label>Address<input name="address" maxLength={300} /></label><div className="modal-actions"><button type="button" className="button button-secondary" onClick={() => setModal(false)}>Cancel</button><button className="button button-primary" disabled={busy}>{busy ? 'Saving…' : 'Save contact'}</button></div></form></Modal>}</div>
}

function Reports({ currency }: { currency: string }) {
  const [summary, setSummary] = useState<Summary | null>(null); const [rows, setRows] = useState<Transaction[]>([]); const [error, setError] = useState('')
  useEffect(() => { Promise.all([api.summary(monthStart(), today()), api.transactions()]).then(([report, transactions]) => { setSummary(report.data); setRows(transactions.data) }).catch((e) => setError(messageFrom(e))) }, [])
  return <div className="page-content"><PageHeading kicker="A PERIODIC VIEW OF YOUR NUMBERS" title="Reports" action={<button className="button button-secondary" onClick={() => downloadCsv(['Date,Type,Description,Category,Amount', ...rows.map((r) => `${r.transaction_date},${typeLabel[r.type]},"${r.description.replaceAll('"', '""')}",${r.category},${r.amount}`)].join('\n'), 'fintrack-report.csv')}><FileDown size={16} /> Export CSV</button>} />{error && <div className="error-banner">{error}</div>}<section className="report-intro"><div><span className="eyebrow">MONTHLY SUMMARY</span><h2>{new Date().toLocaleDateString(undefined, { month: 'long', year: 'numeric' })}</h2><p>Based on recorded transactions. Simplified management view.</p></div><FileText size={25} /></section><div className="metric-grid report-metrics">{[['Income', summary?.income], ['Expenses', summary?.expenses], ['Net profit', summary?.profit], ['Cash movement', summary?.cash_balance]].map(([label, value]) => <article className="metric-card" key={String(label)}><div className="metric-top"><span>{label}</span></div><strong className="metric-value">{typeof value === 'number' ? formatMoney(value, currency) : '—'}</strong><span className="metric-note">This month</span></article>)}</div><section className="panel table-panel"><div className="panel-heading"><div><h2>Included transactions</h2><p>All recorded transactions for reference</p></div></div>{rows.length ? <TransactionTable rows={rows} currency={currency} /> : <EmptyState title="No records for this report" detail="Transactions will be listed here once recorded." />}</section></div>
}

function Integrations() {
  const [events, setEvents] = useState<SNSIntegrationEvent[]>([])
  const [status, setStatus] = useState<SNSIntegrationStatus | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState('')
  async function load() {
    try {
      const [activity, integrationStatus] = await Promise.all([api.snsActivity(30), api.snsStatus()])
      setEvents(activity.data)
      setStatus(integrationStatus.data)
      setError('')
    } catch (requestError) {
      setError(messageFrom(requestError))
    }
  }
  useEffect(() => { void load() }, [])
  async function trigger(kind: 'daily' | 'weekly' | 'monthly') {
    setBusy(kind)
    setError('')
    setNotice('')
    try {
      if (kind === 'daily') await api.triggerDailySummary(today())
      else if (kind === 'weekly') await api.triggerWeeklySummary(today())
      else await api.triggerMonthlyReport()
      setNotice(`${kind[0].toUpperCase()}${kind.slice(1)} analysis queued.`)
      await load()
    } catch (requestError) {
      setError(messageFrom(requestError))
    } finally {
      setBusy('')
    }
  }
  async function retry(event: SNSIntegrationEvent) {
    setBusy(event.id)
    setError('')
    try {
      await api.retrySnsEvent(event.id)
      setNotice('Failed workflow event queued for retry.')
      await load()
    } catch (requestError) {
      setError(messageFrom(requestError))
    } finally {
      setBusy('')
    }
  }
  return <div className="page-content">
    <PageHeading kicker="EXTERNAL AUTOMATION" title="Integrations" action={<button className="button button-secondary" onClick={() => void load()}><Activity size={16} /> Refresh events</button>} />
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status"><Check size={16} />{notice}</div>}
    <section className="integration-banner"><div className="integration-orbit"><Activity size={23} /></div><div><span className="eyebrow">CONFIGURATION STATUS ONLY</span><h2>{status?.enabled ? 'Webhook automation is enabled.' : 'Automation is opt-in.'}</h2><p>{status?.message ?? 'Loading workflow configuration status.'} FinTrack sends verified transaction-derived payloads to backend-configured webhook URLs; secrets are never sent to the browser.</p></div><span className={`event-status ${status?.enabled ? 'status-enabled' : ''}`}>{status?.configured_workflows ?? 0} / {status?.total_workflows ?? 0} workflows configured</span></section>
    <section className="panel table-panel"><div className="panel-heading"><div><h2>Financial summaries</h2><p>Request analysis from recorded transaction data</p></div></div><div className="workflow-actions"><button className="button button-secondary" disabled={Boolean(busy)} onClick={() => void trigger('daily')}>{busy === 'daily' ? 'Queuing…' : 'Send daily summary'}</button><button className="button button-secondary" disabled={Boolean(busy)} onClick={() => void trigger('weekly')}>{busy === 'weekly' ? 'Queuing…' : 'Send weekly summary'}</button><button className="button button-secondary" disabled={Boolean(busy)} onClick={() => void trigger('monthly')}>{busy === 'monthly' ? 'Queuing…' : 'Send monthly report'}</button></div></section>
    <section className="panel table-panel"><div className="panel-heading"><div><h2>Workflow execution history</h2><p>Business-scoped webhook event status and retry history</p></div><span className="record-count">{events.length} events</span></div>{events.length ? <div className="table-scroll"><table><thead><tr><th>Workflow</th><th>Event</th><th>Status</th><th>Attempts</th><th>Execution</th><th>Recorded</th><th>Action</th></tr></thead><tbody>{events.map((event) => <tr key={event.id}><td>{event.workflow_name}</td><td><code className="event-code">{event.event_type}</code></td><td><span className={`event-status status-${event.status}`}>{event.status}</span>{event.error_message && <div className="event-error">{event.error_message}</div>}</td><td>{event.attempt_count}</td><td><code className="event-code">{event.execution_reference ?? '—'}</code></td><td className="date-cell">{new Date(event.created_at).toLocaleString()}</td><td>{event.status === 'failed' && <button className="small-action" disabled={Boolean(busy)} onClick={() => void retry(event)}>{busy === event.id ? 'Retrying…' : 'Retry'}</button>}</td></tr>)}</tbody></table></div> : <EmptyState title="No workflow events yet" detail="Transaction activity and requested summaries will appear here." />}</section>
    <p className="accounting-note">Daily, weekly, and monthly summaries can be requested here. For automatic scheduled delivery, configure the scheduler in your verified SNS Workbench workflow to call the authenticated FinTrack API; the integration does not assume an undocumented platform schedule or callback contract.</p>
  </div>
}

function SettingsPage({ user }: { user: SessionUser }) { return <div className="page-content"><PageHeading kicker="WORKSPACE PREFERENCES" title="Settings" /><section className="panel settings-panel"><div className="panel-heading"><div><h2>Business profile</h2><p>Workspace details associated with your account</p></div></div><dl className="settings-list"><div><dt>Business name</dt><dd>{user.business.name}</dd></div><div><dt>Owner</dt><dd>{user.business.owner_name}</dd></div><div><dt>Account email</dt><dd>{user.email}</dd></div><div><dt>Currency</dt><dd>{user.business.currency}</dd></div></dl><div className="settings-note"><Tag size={17} /><span>Profile editing and password reset are not available yet. Keep your login credentials secure.</span></div></section></div> }

function downloadCsv(content: string, filename: string) { const blob = new Blob([content], { type: 'text/csv;charset=utf-8' }); const url = URL.createObjectURL(blob); const anchor = document.createElement('a'); anchor.href = url; anchor.download = filename; anchor.click(); URL.revokeObjectURL(url) }

export default App
