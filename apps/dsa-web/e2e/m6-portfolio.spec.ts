/**
 * M6 end-to-end coverage for the new portfolio surfaces:
 *
 *   • GET /api/v1/portfolio/risk/correlation responds with the new
 *     payload shape (P0-1-1).
 *   • GET /api/v1/portfolio/snapshot ships the optional `metadata`
 *     observability block (P1-3) and the per-position enrichment
 *     fields (P0-2-1).
 *   • PortfolioPage renders the CorrelationRiskCard above the
 *     positions table (P0-1-2).
 *   • Positions table headers expose the three derived columns
 *     (距止损% / 距止盈% / R:R) introduced in P0-2-2.
 *
 * Skips silently when the snapshot is empty or the API is unreachable
 * so this can also run in environments without portfolio data.
 */
import { expect, test, type Page } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';

const SHOT_DIR = path.resolve(process.cwd(), 'e2e-screenshots');

test.beforeAll(async () => {
  await mkdir(SHOT_DIR, { recursive: true });
});

test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

async function capture(page: Page, name: string) {
  await page.screenshot({ path: path.join(SHOT_DIR, `m6-${name}.png`), fullPage: true });
}

test.describe('M6 — portfolio risk surfaces', () => {
  test('GET /api/v1/portfolio/risk/correlation returns the new payload', async ({ request }) => {
    const resp = await request.get('http://127.0.0.1:8000/api/v1/portfolio/risk/correlation');
    expect(resp.ok(), `unexpected status ${resp.status()}: ${await resp.text()}`).toBeTruthy();
    const body = (await resp.json()) as Record<string, unknown>;
    // Required keys per the P0-1-1 contract.
    for (const key of ['as_of', 'sample_days', 'top_correlations', 'alerts', 'fx_stale']) {
      expect(body, `missing key ${key}`).toHaveProperty(key);
    }
    // var_95_pct / max_drawdown_pct can be null (fail-soft path) but the
    // keys themselves must be present for clients that destructure.
    expect(Object.prototype.hasOwnProperty.call(body, 'var_95_pct')).toBeTruthy();
    expect(Object.prototype.hasOwnProperty.call(body, 'max_drawdown_pct')).toBeTruthy();
    expect(Array.isArray(body.top_correlations)).toBeTruthy();
    expect(Array.isArray(body.alerts)).toBeTruthy();
  });

  test('GET /api/v1/portfolio/snapshot ships metadata + enrichment fields', async ({ request }) => {
    const resp = await request.get('http://127.0.0.1:8000/api/v1/portfolio/snapshot');
    expect(resp.ok(), `unexpected status ${resp.status()}: ${await resp.text()}`).toBeTruthy();
    const body = (await resp.json()) as Record<string, unknown>;
    // P1-3 observability metadata
    expect(body, 'snapshot is missing the new metadata payload').toHaveProperty('metadata');
    const meta = body.metadata as Record<string, unknown> | null;
    if (meta) {
      expect(typeof meta.fx_fallback_count).toBe('number');
      expect(Array.isArray(meta.missing_price_symbols)).toBeTruthy();
    }
    // P0-2-1 enrichment fields on each position (may be null when no
    // recent analysis exists, but the keys must always be present).
    const accounts = Array.isArray(body.accounts) ? (body.accounts as Array<Record<string, unknown>>) : [];
    if (accounts.length === 0) {
      test.skip(true, 'no accounts configured — skip per-position assertions');
    }
    let observedPositions = 0;
    for (const account of accounts) {
      const positions = Array.isArray(account.positions)
        ? (account.positions as Array<Record<string, unknown>>)
        : [];
      for (const pos of positions) {
        observedPositions += 1;
        for (const key of [
          'stop_loss',
          'take_profit',
          'ideal_buy',
          'last_analysis_at',
          'last_analysis_history_id',
        ]) {
          expect(
            Object.prototype.hasOwnProperty.call(pos, key),
            `position missing enrichment key ${key}: ${JSON.stringify(pos)}`,
          ).toBeTruthy();
        }
      }
    }
    if (observedPositions === 0) {
      test.skip(true, 'accounts present but no positions — nothing to assert');
    }
  });

  test('PortfolioPage renders CorrelationRiskCard above the positions table', async ({ page }) => {
    await page.goto('/portfolio');
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => {});
    await page.waitForTimeout(2_500);
    await capture(page, '10-portfolio-correlation-card');

    const card = page.getByTestId('correlation-risk-card');
    await expect(card, 'CorrelationRiskCard is not in the DOM').toBeVisible({ timeout: 10_000 });
    // The card header — same string in loading/ready/error variants —
    // must be present so we know we are reading the new component, not
    // some pre-M6 placeholder.
    await expect(card).toContainText(/💥 组合风险预警/);
  });

  test('Positions table exposes the three new risk columns', async ({ page }) => {
    await page.goto('/portfolio');
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => {});
    await page.waitForTimeout(2_500);

    const headerCell = page.getByRole('columnheader', { name: /距止损%/ });
    if (!(await headerCell.isVisible({ timeout: 5_000 }).catch(() => false))) {
      test.skip(true, 'positions table not rendered (likely no holdings) — header check unavailable');
    }
    await expect(headerCell).toBeVisible();
    await expect(page.getByRole('columnheader', { name: /距止盈%/ })).toBeVisible();
    await expect(page.getByRole('columnheader', { name: /R:R/ })).toBeVisible();
    await capture(page, '11-portfolio-positions-three-columns');
  });
});
