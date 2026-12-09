import { assign, customGet } from '@yqg/resource';

export interface Application {
  id: number;
  name: string;
  region: string;
  level: string;
  business: number;
  project: number;
}

export interface ListApplicationsResponse {
  status: {
    code: number;
    detail: string;
    serverResponseTime: number;
  };
  body: {
    data: Application[];
    total: number;
  };
}

export default assign({
  urlPrefix: '/atticus/common',

  listApplications: customGet('listApplications'),
});
