import { assign, axios, customGet, customPost, customPut } from '@yqg/resource';

const URL_PREFIX = '/lifesaver';

export default assign({
  urlPrefix: URL_PREFIX,

  // Experiments
  listExperiments: customGet('experiments'),
  getExperiment: customGet('experiments/:experimentId'),
  createExperiment: customPost('experiments'),
  updateExperiment: customPut('experiments/:experimentId'),
  updateExperimentAdmins: customPut('experiments/:experimentId/admins'),

  // Runs (admin-only read endpoints)
  createRun: customPost('runs/experiments/:experimentId/runs'),
  listRuns: customGet('runs/experiments/:experimentId/runs'),
  getRun: customGet('runs/:runId'),
  getRunResult: customGet('runs/:runId/result'),
  getRunReport: customGet('runs/:runId/report'),

  // ``@yqg/resource`` placeholder regex is ``/\/:([^/]+)/`` — anything
  // between ``/:`` and the next ``/`` is one capture. Backend uses
  // Google-AIP custom verbs (``runs/{id}:cancel``) where ``:cancel``
  // is part of the same segment as the id. The library can't model
  // that, so we hand-roll these two with axios directly.
  cancelRun: ({ runId }: { runId: string }) =>
    axios.post(`${URL_PREFIX}/runs/${encodeURIComponent(runId)}:cancel`),
  regenerateReport: ({ runId }: { runId: string }) =>
    axios.post(`${URL_PREFIX}/runs/${encodeURIComponent(runId)}/report:regenerate`),

  // Frontend-only batch + samples endpoints
  batchLastRuns: customPost('runs/last-runs'),
  listRunSamples: customGet('runs/:runId/samples'),
  getRunSampleDetail: customGet('runs/:runId/samples/:sampleId'),

  // Options
  getAllOptions: customGet('options/all'),
  trySample: customPost('options/try-sample'),

  // Evaluator
  dryRun: customPost('evaluator/dry-run'),

  // Reviews
  listReviewExperiments: customGet('reviews/experiments'),
  listExperimentReviewRuns: customGet('reviews/experiments/:experimentId/runs'),
  listExperimentAssigneeStats: customGet('reviews/experiments/:experimentId/assignee-stats'),
  listExperimentSamples: customGet('reviews/experiments/:experimentId/samples'),
  getExperimentStats: customGet('reviews/experiments/:experimentId/stats'),
  getSampleDetail: customPost('reviews/samples/:runId/:sampleId/detail'),
  submitReview: customPost('reviews/samples/:runId/:sampleId/submit'),
  reassignSample: customPost('reviews/samples/:runId/:sampleId/reassign'),
  batchReassignSamples: customPost('reviews/samples/batch-reassign'),
  remindExperiment: customPost('reviews/experiments/:experimentId/remind'),
  skipSample: customPost('reviews/samples/:runId/:sampleId/skip'),
});
