import { useQuery } from '@tanstack/react-query'
import { BadgeCheck, CircleAlert, Database, RefreshCw } from 'lucide-react'
import { fetchHealth } from '../api/health'
import { PageHeading, Panel } from '../components/State'

export function HealthPage() {
  const health = useQuery({ queryKey: ['system-health'], queryFn: ({ signal }) => fetchHealth(signal), retry: false, staleTime: 0 })
  const updating = health.isFetching
  const connected = health.data === 'healthy' && !health.isError
  const label = updating ? 'Checking connection' : connected ? 'Connected' : 'Service unavailable'
  const description = updating ? 'Waiting for the API to verify its database connection.'
    : connected ? 'The API is reachable and PostgreSQL is responding.' : 'The API or PostgreSQL did not respond to the health check.'
  const Icon = updating ? Database : connected ? BadgeCheck : CircleAlert
  return <>
    <PageHeading title="System health" description="Check whether the API and PostgreSQL are responding." />
    <Panel title="API and database" className="system-panel">
      <div role="status" className={`health-state ${updating ? 'neutral' : connected ? 'positive' : 'negative'}`}>
        <span><Icon size={22} aria-hidden="true" /></span><div><strong>{label}</strong><p>{description}</p></div>
      </div>
      <button className="button button-primary" disabled={updating} onClick={() => void health.refetch()}>
        <RefreshCw size={16} aria-hidden="true" /> Check again
      </button>
    </Panel>
  </>
}

