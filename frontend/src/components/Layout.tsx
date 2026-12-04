import { Activity, ChartColumn, CircleHelp, Compass, Database, Layers3, LayoutDashboard, Menu, Moon, Sun, TrendingUp, X } from 'lucide-react'
import { Suspense, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router'
import { backendWarming, subscribeToBackend } from '../api/backend'
import { Skeleton } from './State'

const navigation = [
  { to: '/', name: 'Overview', icon: LayoutDashboard },
  { to: '/revenue', name: 'Revenue analytics', icon: TrendingUp },
  { to: '/profit', name: 'Profit analytics', icon: ChartColumn },
  { to: '/investigation', name: 'Investigation', icon: Compass },
  { to: '/anomalies', name: 'Anomaly monitor', icon: Activity },
  { to: '/analyst', name: 'AI analyst', icon: CircleHelp },
  { to: '/health', name: 'System health', icon: Database },
] as const

function Navigation({ onNavigate }: { onNavigate?: () => void }) {
  return <>
    <Link className="brand" to="/" onClick={onNavigate}>
      <span className="brand-icon"><Layers3 size={21} strokeWidth={2.25} aria-hidden="true" /></span>
      <div>InsightForge<span>AI</span></div>
    </Link>
    <nav aria-label="Main navigation" className="nav">
      {navigation.map(({ to, name, icon: Icon }, index) => <NavLink key={to} to={to} end={to === '/'} onClick={onNavigate}
        className={({ isActive }) => `nav-link${isActive ? ' active' : ''}${index === 5 ? ' nav-divider' : ''}`}>
        <Icon size={18} aria-hidden="true" /><span>{name}</span>
      </NavLink>)}
    </nav>
    <div className="sidebar-footer"><span className="workspace-mark">R</span><div><strong>Retail workspace</strong><span>Demonstration</span></div></div>
  </>
}

function initialTheme(): 'light' | 'dark' {
  const value = localStorage.getItem('insightforge-theme')
  if (value === 'light' || value === 'dark') return value
  return window.matchMedia?.('(prefers-color-scheme: dark)')?.matches ? 'dark' : 'light'
}

export function Layout() {
  const [theme, setTheme] = useState(initialTheme)
  const warming = useSyncExternalStore(subscribeToBackend, backendWarming)
  const dialog = useRef<HTMLDialogElement>(null)
  const location = useLocation()
  const active = navigation.find((item) => item.to === location.pathname)?.name ?? 'Page not found'

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('insightforge-theme', theme)
  }, [theme])

  useEffect(() => { document.title = `${active} | InsightForge AI` }, [active])
  useEffect(() => {
    const desktop = window.matchMedia?.('(min-width: 900px)')
    const closeOnDesktop = (event: MediaQueryListEvent) => { if (event.matches) dialog.current?.close() }
    desktop?.addEventListener?.('change', closeOnDesktop)
    return () => desktop?.removeEventListener?.('change', closeOnDesktop)
  }, [])

  return <div className="app-shell">
    <a className="skip-link" href="#main-content">Skip to content</a>
    <aside className="sidebar"><Navigation /></aside>
    <dialog ref={dialog} className="mobile-nav" aria-label="Workspace navigation" onClick={(event) => {
      if (event.target === event.currentTarget) dialog.current?.close()
    }}><div className="mobile-nav-inner">
      <button className="icon-button mobile-close" type="button" aria-label="Close navigation" onClick={() => dialog.current?.close()}><X size={20} /></button>
      <Navigation onNavigate={() => dialog.current?.close()} />
    </div></dialog>
    <div className="workspace">
      <header className="topbar">
        <div className="topbar-left">
          <button type="button" className="icon-button menu-button" aria-label="Open navigation" onClick={() => dialog.current?.showModal()}><Menu size={22} /></button>
          <span className="breadcrumb"><span>Workspace</span><span aria-hidden="true">/</span><strong>{active}</strong></span>
        </div>
        <div className="topbar-right">
          <span className="dataset-label"><Database size={14} aria-hidden="true" /> <span>Synthetic demonstration data</span></span>
          <button type="button" className="icon-button theme-toggle" aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} theme`}
            onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}>{theme === 'light' ? <Moon size={18} /> : <Sun size={18} />}</button>
        </div>
      </header>
      <main className="page" id="main-content" tabIndex={-1}>
        {warming && <p className="notice" role="status">Starting the free analytics service. This can take about a minute.</p>}
        <Suspense fallback={<Skeleton label="Loading page" />}><Outlet /></Suspense>
      </main>
    </div>
  </div>
}
