/** 评测中心（实验）前端路由路径 */
export const EXPERIMENT_LIST_PATH = '/experiment';
export const EXPERIMENT_CREATE_PATH = '/experiment/create';
export const MY_REVIEWS_PATH = '/experiment/reviews';
export const experimentDetailPath = (id: string) => `/experiment/${id}`;
export const experimentEditPath = (id: string) => `/experiment/${id}/edit`;
export const experimentRunsPath = (id: string) => `/experiment/${id}/runs`;
export const experimentRunDetailPath = (id: string, runId: string) =>
  `/experiment/${id}/runs/${runId}`;
export const experimentCopyPath = (id: string) =>
  `${EXPERIMENT_CREATE_PATH}?copyFrom=${encodeURIComponent(id)}`;
