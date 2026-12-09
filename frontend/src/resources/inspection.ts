import { assign, customGet, customPost, customPut, customDelete } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/inspection',

  listTasks: customGet('tasks'),
  /** 当前用户可选巡检模型（llm_model_config key + 展示名） */
  listModelOptions: customGet('model-options'),
  getTask: customGet('tasks/:taskId'),
  createTask: customPost('tasks'),
  updateTask: customPut('tasks/:taskId'),
  deleteTask: customDelete('tasks/:taskId'),
  pauseTask: customPost('tasks/:taskId/pause'),
  resumeTask: customPost('tasks/:taskId/resume'),
  triggerTask: customPost('tasks/:taskId/trigger'),
  triggerBurst: customPost('tasks/burst'),

  listHistory: customGet('history'),
  getHistoryDetail: customGet('history/:traceId'),

  reportFeedback: customPost('reports/:reportId/feedback'),
  batchAdoptReports: customPost('reports/batch-adopt'),
});
