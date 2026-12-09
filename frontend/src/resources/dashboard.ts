import { assign, customGet } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/dashboard',

  getOverview: customGet('overview'),
  getTrends: customGet('trends'),
  getSourceDist: customGet('source-dist'),
  getAgentStats: customGet('agent-stats'),
  getAlertStats: customGet('alert-stats'),
  getAlertRuleRanking: customGet('alert-rule-ranking'),
  getAlertFilterOptions: customGet('alert-filter-options'),
  getInspectionStats: customGet('inspection-stats'),
  getLangfuseMetrics: customGet('langfuse-metrics'),
  getViewers: customGet('viewers'),
});

export const QualityRiskResource = assign({
  urlPrefix: '/atticus/quality-risk',

  getStats: customGet('stats'),
  getThresholds: customGet('thresholds'),
  getReports: customGet('reports'),
  getScans: customGet('scans'),
  getScanDetail: customGet('scans/:scanId'),
  getActions: customGet('actions'),
  getViewers: customGet('viewers'),
  getLangfuseKpis: customGet('langfuse-kpis'),
  getAgentErrors: customGet('agent-errors'),
});

export const ModelRoutingResource = assign({
  urlPrefix: '/atticus/ops',

  getSnapshot: customGet('model-routing'),
  getSummary: customGet('model-routing/summary'),
  getTimeseries: customGet('model-routing/timeseries'),
});
