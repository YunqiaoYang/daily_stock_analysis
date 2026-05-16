/**
 * P2-Z3 — visual regression / inspection capture for the four panels we
 * touched in P2. Runs against the dev server that playwright.config.ts
 * starts (vite on :4173 + uvicorn on :8000). Skips silently when the
 * default account or persona snapshot is missing so this spec can run
 * in any environment.
 *
 * Screenshots land in apps/dsa-web/e2e-screenshots/ and are committed
 * alongside the analysis notes.
 */
import { test } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';

const SHOT_DIR = path.resolve(process.cwd(), 'e2e-screenshots');

test.beforeAll(async () => {
  await mkdir(SHOT_DIR, { recursive: true });
});

// P2 visual capture uses a wider, higher-density viewport so the
// dense PortfolioPage panels read in the screenshots.
test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });

async function capture(page: import('@playwright/test').Page, name: string) {
  // Full-page so we see how content flows below the fold; helps reveal
  // density / spacing issues that a viewport-only shot would hide.
  await page.screenshot({ path: path.join(SHOT_DIR, `${name}.png`), fullPage: true });
}

test.describe('P2 visual capture', () => {
  test('home page — default workspace', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => {});
    // Allow the dashboard initial fetches a beat
    await page.waitForTimeout(1500);
    await capture(page, '01-home-default');
  });

  test('home page — report file panel filter + badge (P1-D + P2-5)', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => {});
    await page.waitForTimeout(1500);

    // ReportFilePanel lives in the home sidebar; capture the filter
    // toolbar visibly. It only renders when ≥2 kinds exist.
    const filterToolbar = page.getByTestId('report-file-filter');
    if (await filterToolbar.isVisible({ timeout: 5_000 }).catch(() => false)) {
      await filterToolbar.scrollIntoViewIfNeeded();
      await capture(page, '02-report-file-panel-filter');

      // Toggle 周报 filter if it exists
      const weekly = page.getByTestId('report-file-filter-weekly');
      if (await weekly.isVisible({ timeout: 1_000 }).catch(() => false)) {
        await weekly.click();
        await page.waitForTimeout(500);
        await capture(page, '03-report-file-panel-weekly-filter-active');
      }
    } else {
      console.log('[p2-visual] ReportFilePanel filter not visible — single kind only');
    }
  });

  async function captureElement(
    page: import('@playwright/test').Page,
    selector: string,
    file: string,
  ) {
    const el = page.locator(selector);
    if (!(await el.isVisible({ timeout: 3_000 }).catch(() => false))) return;
    await el.scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    const box = await el.boundingBox();
    if (!box) return;
    // Pad a few px so neighbouring borders aren't clipped.
    const pad = 8;
    await page.screenshot({
      path: path.join(SHOT_DIR, file),
      clip: {
        x: Math.max(0, box.x - pad),
        y: Math.max(0, box.y - pad),
        width: box.width + pad * 2,
        height: box.height + pad * 2,
      },
    });
  }

  test('portfolio page — stat tiles + risk summary (P2-3)', async ({ page }) => {
    await page.goto('/portfolio');
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => {});
    await page.waitForTimeout(2_000);
    await capture(page, '04-portfolio-all-accounts');

    // Per-section close-ups so the P2 changes are inspectable.
    await captureElement(page, '[data-testid="portfolio-stat-tiles"]', '04a-portfolio-stat-tiles.png');
    await captureElement(page, '[data-testid="portfolio-risk-summary"]', '04b-portfolio-risk-summary.png');

    // Select a single account to trigger TradingStylePanel (P1-C / P2-2)
    const select = page.locator('select').first();
    const optionCount = await select.locator('option').count();
    if (optionCount > 1) {
      const firstAccountValue = await select.locator('option').nth(1).getAttribute('value');
      if (firstAccountValue && firstAccountValue !== 'all') {
        await select.selectOption(firstAccountValue);
        await page.waitForTimeout(2_000);
        await capture(page, '05-portfolio-single-account');

        // Capture TradingStylePanel specifically
        const stylePanel = page.getByTestId('trading-style-panel');
        if (await stylePanel.isVisible({ timeout: 5_000 }).catch(() => false)) {
          await stylePanel.scrollIntoViewIfNeeded();
          await page.waitForTimeout(500);
          const box = await stylePanel.boundingBox();
          if (box) {
            await page.screenshot({
              path: path.join(SHOT_DIR, '06-trading-style-panel.png'),
              clip: { x: box.x, y: box.y, width: box.width, height: box.height },
            });
          }
        }

        // Capture event ledger grid (P2-4)
        // Scroll to event ledger section
        const tradeRow = page.locator('[data-testid^="trade-row-"]').first();
        if (await tradeRow.isVisible({ timeout: 3_000 }).catch(() => false)) {
          await tradeRow.scrollIntoViewIfNeeded();
          await page.waitForTimeout(500);
          await capture(page, '07-portfolio-event-ledger-grid');
          // Close-up: a few trade rows + header
          const ledgerSection = page.locator('div.max-h-64.overflow-auto.rounded-lg').first();
          if (await ledgerSection.isVisible({ timeout: 1_000 }).catch(() => false)) {
            await ledgerSection.scrollIntoViewIfNeeded();
            await page.waitForTimeout(200);
            const box = await ledgerSection.boundingBox();
            if (box) {
              await page.screenshot({
                path: path.join(SHOT_DIR, '07a-event-ledger-trade-close.png'),
                clip: {
                  x: Math.max(0, box.x - 8),
                  y: Math.max(0, box.y - 30),
                  width: box.width + 16,
                  height: box.height + 38,
                },
              });
            }
          }
        }
      }
    }
  });

  test('history report detail — TraderReviewCard slot (P1-A + P2-1)', async ({ page }) => {
    // Hit backend directly (bypasses vite proxy quirks that can race the
    // dev-server boot order); fall back to the local proxy when needed.
    let body: { items?: Array<{ id: number }> } | null = null;
    for (const base of ['http://127.0.0.1:8000', '']) {
      const resp = await page.request.get(`${base}/api/v1/history?limit=1`).catch(() => null);
      if (resp && resp.ok()) {
        body = (await resp.json()) as { items?: Array<{ id: number }> };
        break;
      }
    }
    if (!body) {
      test.skip(true, 'history endpoint unreachable');
      return;
    }
    const recordId = body.items?.[0]?.id;
    if (!recordId) {
      test.skip(true, 'no history records available');
      return;
    }

    // Open the report via the home page's historyId param (P1-B route)
    await page.goto(`/?historyId=${recordId}`);
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => {});
    await page.waitForTimeout(2_500);
    await capture(page, '08-report-detail-default');

    // If a TraderReviewCard happens to be rendered (PERSONA_ENABLED
    // + snapshot), shoot it isolated.
    const trader = page.getByTestId('trader-review-card');
    if (await trader.isVisible({ timeout: 2_000 }).catch(() => false)) {
      await trader.scrollIntoViewIfNeeded();
      await page.waitForTimeout(300);
      const box = await trader.boundingBox();
      if (box) {
        await page.screenshot({
          path: path.join(SHOT_DIR, '09-trader-review-card.png'),
          clip: { x: box.x, y: box.y, width: box.width, height: box.height },
        });
      }
    } else {
      console.log('[p2-visual] TraderReviewCard not rendered — likely no persona snapshot in DB');
    }
  });
});
