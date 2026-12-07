import { useEffect, useState } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AppShell } from '@/components/layout/AppShell'
import { LoadingState } from '@/components/shared/page'
import { useDemoStore } from '@/lib/store'
import { ContextStudioPage } from '@/pages/ContextStudioPage'
import { ProjectsIndexPage, ProjectOverviewPage } from '@/pages/ProjectPages'
import { RunsPage } from '@/pages/RunsPage'
import { RunDetailPage } from '@/pages/RunDetailPage'
import { ApprovalsPage } from '@/pages/ApprovalsPage'
import { PoliciesPage } from '@/pages/PoliciesPage'
import { IntegrationsPage } from '@/pages/IntegrationsPage'
import { ValidationReportsPage } from '@/pages/ValidationReportsPage'
import { AgentsPage } from '@/pages/AgentsPage'
import { AgentDetailPage } from '@/pages/AgentDetailPage'
import { AgentsLayout } from '@/components/layout/AgentsLayout'
import { OpsConsolePage } from '@/pages/OpsConsolePage'

export default function App() {
  const hydrate = useDemoStore((s) => s.hydrate)
  const hydrated = useDemoStore((s) => s.hydrated)
  const [hydrateError, setHydrateError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        await hydrate()
        if (!cancelled) setHydrateError(null)
      } catch (err) {
        if (!cancelled) {
          setHydrateError(err instanceof Error ? err.message : String(err))
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [hydrate])

  // HIL / runs arrive via webhooks while the SPA stays open — refresh on focus
  // so Approvals badges and lists match the control plane.
  useEffect(() => {
    function onFocus() {
      void hydrate().catch(() => {
        /* keep last good snapshot; hydrate errors surface on first load */
      })
    }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [hydrate])

  if (!hydrated) {
    return (
      <div className="flex min-h-full flex-col items-center justify-center gap-3 px-6 text-center">
        {hydrateError ? (
          <>
            <p className="text-sm text-[var(--color-fg)]">Console failed to load control-plane state.</p>
            <p className="max-w-lg text-xs text-[var(--color-fg-dim)]">{hydrateError}</p>
            <button
              type="button"
              className="rounded-md border border-[var(--color-border)] px-3 py-1.5 text-sm"
              onClick={() => {
                setHydrateError(null)
                void hydrate()
                  .then(() => setHydrateError(null))
                  .catch((err) => setHydrateError(err instanceof Error ? err.message : String(err)))
              }}
            >
              Retry
            </button>
          </>
        ) : (
          <LoadingState />
        )}
      </div>
    )
  }

  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<Navigate to="/ops" replace />} />
          <Route path="ops" element={<OpsConsolePage />} />
          <Route path="context" element={<ContextStudioPage />} />
          <Route path="integrations" element={<IntegrationsPage />} />
          <Route path="projects" element={<ProjectsIndexPage />} />
          <Route path="projects/:projectId" element={<ProjectOverviewPage />} />
          <Route path="projects/:projectId/runs" element={<RunsPage />} />
          <Route path="projects/:projectId/runs/:runId" element={<RunDetailPage />} />
          <Route path="projects/:projectId/approvals" element={<ApprovalsPage />} />
          <Route path="projects/:projectId/policies" element={<PoliciesPage />} />
          <Route path="projects/:projectId/validation" element={<ValidationReportsPage />} />
          <Route path="projects/:projectId/agents" element={<AgentsLayout />}>
            <Route index element={<AgentsPage />} />
            <Route path=":agentId" element={<AgentDetailPage />} />
          </Route>
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
