import { lazy } from 'react'
import { Link, Route, Routes } from 'react-router'
import { Layout } from './components/Layout'
import { AnalyticsGate, PageHeading } from './components/State'
import { HealthPage } from './pages/SystemPages'

const Overview = lazy(() => import('./pages/Overview').then((page) => ({ default: page.Overview })))
const AnalyticsPage = lazy(() => import('./pages/AnalyticsPages').then((page) => ({ default: page.AnalyticsPage })))
const InvestigationPage = lazy(() => import('./pages/Investigation').then((page) => ({ default: page.InvestigationPage })))
const AnomalyPage = lazy(() => import('./pages/Anomalies').then((page) => ({ default: page.AnomalyPage })))
const AnalystPage = lazy(() => import('./pages/Analyst'))

export default function App() {
  return <Routes><Route element={<Layout />}>
    <Route index element={<AnalyticsGate>{(options, initial) => <Overview options={options} initial={initial} />}</AnalyticsGate>} />
    <Route path="revenue" element={<AnalyticsGate>{(options, initial) => <AnalyticsPage key="revenue" options={options} initial={initial} />}</AnalyticsGate>} />
    <Route path="profit" element={<AnalyticsGate>{(options, initial) => <AnalyticsPage key="profit" options={options} initial={initial} profit />}</AnalyticsGate>} />
    <Route path="investigation" element={<AnalyticsGate>{(options, initial) => <InvestigationPage options={options} initial={initial} />}</AnalyticsGate>} />
    <Route path="anomalies" element={<AnalyticsGate>{(options, initial) => <AnomalyPage options={options} initial={initial} />}</AnalyticsGate>} />
    <Route path="analyst" element={<AnalystPage />} />
    <Route path="health" element={<HealthPage />} />
    <Route path="*" element={<><PageHeading title="Page not found" description="This workspace page could not be found." /><Link to="/" className="button">Go to overview</Link></>} />
  </Route></Routes>
}
