/**
 * P0-1 (M6) — Portfolio correlation / VaR snapshot card.
 *
 * Renders three trader-facing metrics at the top of PortfolioPage:
 *   • VaR-95 over the past N trading days (red when ≥ 5%)
 *   • Max drawdown over the same window
 *   • The three most-correlated symbol pairs (red ⚠️ when same sector)
 *
 * The component fail-softs the same way the backend does — when the
 * snapshot lacks enough samples the card renders a quiet warning
 * variant instead of throwing or hiding altogether so the trader
 * always knows *why* the metric is unavailable.
 */

import { useEffect, useState } from 'react';
import type {
  PortfolioCorrelationItem,
  PortfolioCorrelationRiskResponse,
} from '../../types/portfolio';

// Hard-coded thresholds per M6 spec §2.1. We deliberately do not
// expose these as env vars — keeping them client-side avoids piling
// more switches into Config.
const VAR95_RED_PCT = 5.0;
const SECTOR_CORR_RED = 0.7;
const CROSS_SECTOR_CORR_AMBER = 0.6;

export interface CorrelationRiskCardProps {
  accountId?: number | null;
  /** Async loader; passed in so the test can stub it directly. */
  loader: () => Promise<PortfolioCorrelationRiskResponse>;
}

type State =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; data: PortfolioCorrelationRiskResponse };

function pairTone(item: PortfolioCorrelationItem): 'red' | 'amber' | 'muted' {
  const abs = Math.abs(item.correlation);
  if (item.sameSector && abs >= SECTOR_CORR_RED) return 'red';
  if (abs >= CROSS_SECTOR_CORR_AMBER) return 'amber';
  return 'muted';
}

function toneClass(tone: 'red' | 'amber' | 'muted'): string {
  if (tone === 'red') return 'text-red-400';
  if (tone === 'amber') return 'text-amber-400';
  return 'text-slate-400';
}

export function CorrelationRiskCard({ accountId, loader }: CorrelationRiskCardProps) {
  const [state, setState] = useState<State>({ kind: 'loading' });

  useEffect(() => {
    let cancelled = false;
    loader()
      .then((data) => {
        if (cancelled) return;
        setState({ kind: 'ready', data });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const message = err instanceof Error ? err.message : String(err);
        setState({ kind: 'error', message });
      });
    return () => {
      cancelled = true;
    };
    // accountId in the deps so a re-render after switching accounts re-fetches.
  }, [accountId, loader]);

  if (state.kind === 'loading') {
    return (
      <section
        data-testid="correlation-risk-card"
        className="rounded-2xl border border-white/10 bg-white/5 p-3 text-xs text-slate-400"
      >
        <div className="font-medium text-slate-300">💥 组合风险预警</div>
        <div className="mt-2 animate-pulse">读取中…</div>
      </section>
    );
  }

  if (state.kind === 'error') {
    return (
      <section
        data-testid="correlation-risk-card"
        className="rounded-2xl border border-amber-500/30 bg-amber-500/5 p-3 text-xs"
      >
        <div className="font-medium text-amber-300">💥 组合风险预警 · 暂不可用</div>
        <div className="mt-1 text-amber-200/80">{state.message}</div>
      </section>
    );
  }

  const { data } = state;
  const varHigh =
    typeof data.var95Pct === 'number' && data.var95Pct >= VAR95_RED_PCT;
  return (
    <section
      data-testid="correlation-risk-card"
      className={`rounded-2xl border p-3 text-xs ${
        varHigh
          ? 'border-red-500/40 bg-red-500/5 text-red-100'
          : 'border-white/10 bg-white/5 text-slate-200'
      }`}
    >
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">💥 组合风险预警</h3>
        <span className="text-[11px] text-slate-400">
          {data.sampleDays} 个交易日{data.fxStale ? ' · FX 过期' : ''}
        </span>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-3">
        <div>
          <div className="text-[11px] text-slate-400">VaR-95</div>
          <div
            data-testid="correlation-risk-var"
            className={`text-lg font-semibold ${
              varHigh ? 'text-red-400' : 'text-slate-100'
            }`}
          >
            {data.var95Pct === null || data.var95Pct === undefined
              ? '—'
              : `${data.var95Pct.toFixed(2)}%`}
            {varHigh ? <span className="ml-1 text-[11px]">(高)</span> : null}
          </div>
        </div>
        <div>
          <div className="text-[11px] text-slate-400">最大回撤</div>
          <div
            data-testid="correlation-risk-max-drawdown"
            className="text-lg font-semibold text-slate-100"
          >
            {data.maxDrawdownPct === null || data.maxDrawdownPct === undefined
              ? '—'
              : `${data.maxDrawdownPct.toFixed(2)}%`}
          </div>
        </div>
      </div>

      {data.topCorrelations.length > 0 ? (
        <div className="mt-3">
          <div className="text-[11px] text-slate-400">高相关持仓</div>
          <ul className="mt-1 space-y-0.5">
            {data.topCorrelations.map((item) => (
              <li
                key={`${item.symbolA}-${item.symbolB}`}
                className={`text-[12px] ${toneClass(pairTone(item))}`}
              >
                • {item.symbolA} + {item.symbolB}: ρ={item.correlation.toFixed(2)}
                {item.sameSector ? ' (同板块 ⚠️)' : ''}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {data.alerts.length > 0 ? (
        <div className="mt-3 rounded-md border border-amber-500/30 bg-amber-500/5 px-2 py-1 text-[11px] text-amber-200">
          {data.alerts.join(' · ')}
        </div>
      ) : null}
    </section>
  );
}
