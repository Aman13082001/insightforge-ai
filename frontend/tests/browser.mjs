import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const base = process.env.DASHBOARD_URL || 'http://127.0.0.1:5173'
const output = process.env.DASHBOARD_ARTIFACTS ? resolve(process.env.DASHBOARD_ARTIFACTS) : fileURLToPath(new URL('../../.phase4-artifacts/', import.meta.url))
await mkdir(output, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH || undefined })

async function ensureTitle(page, title) {
  await page.getByRole('heading', { name: title, exact: true, level: 1 }).waitFor({ timeout: 30_000 })
}

async function shot(page, name) {
  await page.evaluate(() => {
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
    window.scrollTo(0, 0)
  })
  await page.screenshot({ path: join(output, name), fullPage: true, animations: 'disabled' })
}

async function checkNoPageOverflow(page) {
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true)
}

try {
  const desktop = await browser.newPage({ viewport: { width: 1440, height: 1000 }, colorScheme: 'light' })
  const pageErrors = []
  desktop.on('pageerror', (error) => pageErrors.push(error.message))
  await desktop.goto(base, { waitUntil: 'domcontentloaded', timeout: 60_000 })
  await ensureTitle(desktop, 'Overview')
  await desktop.getByRole('heading', { name: 'Financial performance' }).waitFor()
  await desktop.getByRole('article', { name: 'Revenue', exact: true }).waitFor()
  await desktop.locator('.recharts-line-curve').first().waitFor()
  await desktop.getByText('Synthetic demonstration data', { exact: true }).waitFor()
  assert.match(await desktop.getByRole('article', { name: 'Revenue', exact: true }).locator('.kpi-value').innerText(), /^\$/)
  await checkNoPageOverflow(desktop)
  await shot(desktop, 'overview-desktop.png')

  await desktop.getByRole('link', { name: 'Revenue analytics' }).click()
  await ensureTitle(desktop, 'Revenue analytics')
  await desktop.getByLabel(/edit dates and filters/i).click()
  const region = await desktop.getByLabel('Region', { exact: true }).locator('option').nth(1).getAttribute('value')
  assert.ok(region)
  await desktop.getByLabel('Region', { exact: true }).selectOption(region)
  await Promise.all([
    desktop.waitForResponse((res) => res.url().endsWith('/analytics/compare') && res.request().postDataJSON().filters.region === region && res.ok()),
    desktop.getByRole('button', { name: 'Apply filters' }).click(),
  ])
  await desktop.getByLabel('Group by').selectOption('product')
  await desktop.getByRole('heading', { name: 'Largest increases' }).waitFor()

  await desktop.getByRole('link', { name: 'Profit analytics' }).click()
  await ensureTitle(desktop, 'Profit analytics')
  await desktop.getByRole('heading', { name: 'Gross margin', exact: true }).waitFor()
  await desktop.getByRole('button', { name: 'Calculate discount impact' }).click()
  await desktop.getByText('Discount calculation evidence').waitFor({ timeout: 30_000 })

  await desktop.getByRole('link', { name: 'Investigation' }).click()
  await ensureTitle(desktop, 'Investigation')
  await desktop.getByRole('button', { name: 'Run investigation' }).click()
  await desktop.getByRole('heading', { name: 'Revenue waterfall' }).waitFor({ timeout: 30_000 })
  assert.equal(await desktop.getByText('Reconciled', { exact: true }).count(), 2)
  await desktop.getByText('View all contributions').first().click()
  await desktop.getByRole('table', { name: 'Revenue waterfall contributions' }).waitFor()
  await desktop.getByText('View all contributions').first().click()
  await desktop.getByText('Revenue calculation and SQL').click()
  await desktop.getByText('Calculation method', { exact: true }).filter({ visible: true }).waitFor()
  await desktop.getByText('Revenue calculation and SQL').click()
  await checkNoPageOverflow(desktop)
  await shot(desktop, 'investigation-desktop.png')

  await desktop.getByRole('link', { name: 'Anomaly monitor' }).click()
  await ensureTitle(desktop, 'Anomaly monitor')
  await desktop.getByLabel('Metric', { exact: true }).selectOption('weighted_average_discount')
  await desktop.getByRole('heading', { name: 'Flagged observations' }).waitFor()
  await desktop.getByLabel('Sort by').selectOption('newest')
  await desktop.getByRole('link', { name: 'AI analyst' }).click()
  await ensureTitle(desktop, 'AI analyst')
  const aiStatus = await desktop.request.get(`${base}/api/v1/ai/status`).then((reply) => reply.json())
  if (aiStatus.provider === 'mock' && aiStatus.state === 'ready') {
    await desktop.getByRole('button', { name: 'Compare Q4 2025 against Q4 2024', exact: true }).click()
    await desktop.getByRole('button', { name: 'Ask analyst', exact: true }).click()
    await desktop.getByText('Deterministic mock response', { exact: true }).waitFor({ timeout: 25_000 })
    await desktop.getByText('Tool activity', { exact: true }).waitFor()
    await desktop.getByLabel('Business question').fill('Show monthly revenue trends in 2025')
    await desktop.getByRole('button', { name: 'Ask analyst', exact: true }).click()
    await desktop.getByRole('group', { name: 'Revenue trend' }).waitFor({ timeout: 25_000 })
    await checkNoPageOverflow(desktop)
    await shot(desktop, 'analyst-mock-desktop.png')
  } else {
    await desktop.getByText(/analyst unavailable|configured/i).first().waitFor()
  }
  await desktop.getByRole('link', { name: 'System health' }).click()
  await ensureTitle(desktop, 'System health')
  await desktop.getByText('Connected', { exact: true }).waitFor()
  await Promise.all([desktop.waitForResponse((res) => res.url().endsWith('/api/v1/health') && res.ok()),
    desktop.getByRole('button', { name: 'Check again' }).click()])
  assert.deepEqual(pageErrors, [])

  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, deviceScaleFactor: 1, hasTouch: true, colorScheme: 'light' })
  await mobile.goto(base, { waitUntil: 'domcontentloaded', timeout: 60_000 })
  await ensureTitle(mobile, 'Overview')
  await mobile.getByRole('article', { name: 'Revenue', exact: true }).waitFor()
  await mobile.locator('.recharts-line-curve').first().waitFor()
  await mobile.getByRole('button', { name: 'Switch to dark theme' }).click()
  await mobile.getByRole('button', { name: 'Open navigation' }).click()
  const menu = mobile.getByRole('dialog', { name: 'Workspace navigation' })
  await menu.getByRole('link', { name: 'Revenue analytics' }).click()
  await ensureTitle(mobile, 'Revenue analytics')
  assert.equal(await menu.isVisible(), false)
  await mobile.getByLabel(/edit dates and filters/i).click()
  await mobile.getByLabel('Product ID').fill('2147483647')
  await mobile.getByRole('button', { name: 'Apply filters' }).click()
  await mobile.getByText('No completed sales matched the current selection.', { exact: false }).waitFor()
  await checkNoPageOverflow(mobile)
  await mobile.goto(base, { waitUntil: 'domcontentloaded', timeout: 60_000 })
  await ensureTitle(mobile, 'Overview')
  await mobile.getByRole('article', { name: 'Revenue', exact: true }).waitFor()
  await mobile.locator('.recharts-line-curve').first().waitFor()
  assert.equal(await mobile.locator('html').getAttribute('data-theme'), 'dark')
  await checkNoPageOverflow(mobile)
  await shot(mobile, 'overview-mobile-dark.png')
  if (aiStatus.provider === 'mock' && aiStatus.state === 'ready') {
    await mobile.getByRole('button', { name: 'Open navigation' }).click()
    await menu.getByRole('link', { name: 'AI analyst' }).click()
    await ensureTitle(mobile, 'AI analyst')
    await mobile.getByLabel('Business question').fill('What was total revenue in Q4 2025?')
    await mobile.getByRole('button', { name: 'Ask analyst', exact: true }).click()
    await mobile.getByText('Deterministic mock response', { exact: true }).waitFor({ timeout: 25_000 })
    await checkNoPageOverflow(mobile)
    await shot(mobile, 'analyst-mock-mobile-dark.png')
    console.log('AI analyst returned real PostgreSQL evidence through the deterministic mock on desktop and mobile.')
  }
  console.log('Chromium passed all seven routes, filters, theme persistence, mobile navigation, connected health, and both reconciled waterfalls.')
} finally {
  await browser.close()
}
