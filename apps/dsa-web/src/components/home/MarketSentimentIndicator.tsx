import { useEffect, useState } from 'react';
import { sentimentApi } from '../../api/sentiment';
import type { MarketSentimentData } from '../../types/analysis';

function getTemperatureColor(temp?: string): string {
  switch (temp) {
    case 'risk_on': return '#22c55e';
    case 'risk_off': return '#ef4444';
    case 'hot': return '#ef4444';
    case 'warm': return '#f97316';
    case 'neutral': return '#eab308';
    case 'cool': return '#22c55e';
    default: return 'var(--text-muted-text)';
  }
}

function getTemperatureLabel(temp?: string): string {
  switch (temp) {
    case 'risk_on': return '风险偏好';
    case 'risk_off': return '避险';
    case 'hot': return '过热';
    case 'warm': return '偏热';
    case 'neutral': return '中性';
    case 'cool': return '偏冷';
    default: return '—';
  }
}

function getRegimeLabel(regime?: string): string {
  switch (regime) {
    case 'trending_up':
    case 'bull':
      return '趋势上行';
    case 'ranging':
    case 'consolidation':
      return '震荡';
    case 'correction':
      return '回调';
    case 'crash':
    case 'bear':
      return '急跌';
    default: return regime || '—';
  }
}

function getBreadthArrow(health?: string): string {
  switch (health) {
    case 'expanding':
    case 'strong': return '↑';
    case 'contracting':
    case 'weak': return '↓';
    default: return '→';
  }
}

function getBreadthColor(health?: string): string {
  switch (health) {
    case 'expanding':
    case 'strong': return '#22c55e';
    case 'contracting':
    case 'weak': return '#ef4444';
    default: return 'var(--text-muted-text)';
  }
}

interface Props {
  market?: string;
}

export const MarketSentimentIndicator: React.FC<Props> = ({ market = 'cn' }) => {
  const [data, setData] = useState<MarketSentimentData | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    sentimentApi.getMarketSentiment(market)
      .then((result) => { if (!cancelled) { setData(result); setError(false); } })
      .catch(() => { if (!cancelled) setError(true); });
    return () => { cancelled = true; };
  }, [market]);

  if (error || !data || !data.available) {
    return null;
  }

  const tempColor = getTemperatureColor(data.temperature);
  const fearGreed = data.fearGreedScore;
  const fearGreedColor = fearGreed !== undefined
    ? fearGreed >= 60 ? '#22c55e' : fearGreed <= 40 ? '#ef4444' : '#eab308'
    : undefined;

  return (
    <div className="flex items-center gap-3 rounded-xl border border-white/10 bg-black/20 px-3 py-1.5 text-xs">
      <div className="flex items-center gap-1.5">
        <span className="text-[var(--text-muted-text)]">体温</span>
        <span
          className="font-mono font-bold"
          style={{ color: tempColor }}
        >
          {getTemperatureLabel(data.temperature)}
        </span>
      </div>
      {fearGreed !== undefined && (
        <div className="flex items-center gap-1.5">
          <span className="text-[var(--text-muted-text)]">F&G</span>
          <span
            className="font-mono font-bold"
            style={{ color: fearGreedColor }}
          >
            {fearGreed}
          </span>
        </div>
      )}
      <div className="flex items-center gap-1.5">
        <span className="text-[var(--text-muted-text)]">广度</span>
        <span
          className="font-mono font-bold"
          style={{ color: getBreadthColor(data.breadthHealth) }}
        >
          {getBreadthArrow(data.breadthHealth)}
        </span>
      </div>
      <div className="flex items-center gap-1.5">
        <span className="text-[var(--text-muted-text)]">阶段</span>
        <span className="font-mono font-bold text-[var(--text-secondary)]">
          {getRegimeLabel(data.regime)}
        </span>
      </div>
    </div>
  );
};
