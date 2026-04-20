import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { PriceMonitorPanel } from '../PriceMonitorPanel';
import type { SystemConfigItem } from '../../../types/systemConfig';

vi.mock('../SettingsField', () => ({
  SettingsField: ({ item }: { item: { key: string } }) => <div>{item.key}</div>,
}));

describe('PriceMonitorPanel', () => {
  const controlItems: SystemConfigItem[] = [
    {
      key: 'PRICE_MONITOR_ENABLED',
      value: 'true',
      rawValueExists: true,
      isMasked: false,
      schema: {
        key: 'PRICE_MONITOR_ENABLED',
        category: 'system',
        dataType: 'boolean',
        uiControl: 'switch',
        isSensitive: false,
        isRequired: false,
        isEditable: true,
        options: [],
        validation: {},
        displayOrder: 1,
      },
    },
  ];

  it('renders runtime summary and rule details', () => {
    render(
      <PriceMonitorPanel
        items={controlItems}
        issueByKey={{}}
        onChange={vi.fn()}
        status={{
          enabled: true,
          scheduleEnabled: true,
          runtimeActive: true,
          runtimeMode: 'schedule',
          intervalSeconds: 60,
          maxAnalysisAgeHours: 24,
          monitoredStocks: ['AAPL', 'HK00700'],
          usesStockListFallback: false,
          ruleSource: 'runtime',
          ruleCount: 1,
          activeRuleCount: 1,
          triggeredRuleCount: 0,
          lastRefreshAt: '2026-04-20T10:00:00Z',
          lastCheckAt: '2026-04-20T10:00:00Z',
          lastTriggeredAt: '',
          lastTriggeredCount: 0,
          lastError: '',
          message: '当前进程正在运行后台价格监控。',
          rules: [
            {
              stockCode: 'AAPL',
              pointKey: 'take_profit',
              pointLabel: '止盈位',
              signalType: 'take_profit',
              direction: 'above',
              directionLabel: '向上突破',
              price: 180,
              status: 'active',
              description: 'AAPL 止盈位 above 180',
              analysisTime: '2026-04-20T09:30:00',
              referencePrice: 175,
              queryId: 'query-aapl',
            },
          ],
        }}
      />,
    );

    expect(screen.getByText('当前进程正在运行后台价格监控。')).toBeInTheDocument();
    expect(screen.getByText('AAPL, HK00700')).toBeInTheDocument();
    expect(screen.getByText('AAPL 止盈位')).toBeInTheDocument();
    expect(screen.getByText('PRICE_MONITOR_ENABLED')).toBeInTheDocument();
  });

  it('shows empty-state copy when monitor has no rules', () => {
    render(
      <PriceMonitorPanel
        items={controlItems}
        issueByKey={{}}
        onChange={vi.fn()}
        status={{
          enabled: false,
          scheduleEnabled: false,
          runtimeActive: false,
          runtimeMode: '',
          intervalSeconds: 60,
          maxAnalysisAgeHours: 24,
          monitoredStocks: [],
          usesStockListFallback: true,
          ruleSource: 'preview',
          ruleCount: 0,
          activeRuleCount: 0,
          triggeredRuleCount: 0,
          lastRefreshAt: '',
          lastCheckAt: '',
          lastTriggeredAt: '',
          lastTriggeredCount: 0,
          lastError: '',
          message: '价格监控已关闭。',
          rules: [],
        }}
      />,
    );

    expect(screen.getByText('价格监控已关闭。')).toBeInTheDocument();
    expect(screen.getByText('价格监控未开启。')).toBeInTheDocument();
  });
});
