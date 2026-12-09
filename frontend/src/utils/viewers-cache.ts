import { axios } from '@yqg/resource';

export interface ViewersData {
  dashboard: string[];
  quality_risk: string[];
  risk_control: string[];
  eval_center: string[];
  admin_mode: string[];
}

const CACHE_TTL = 5 * 60 * 1000; // 5 minutes

let cached: ViewersData | null = null;
let cacheTime = 0;
let inflightPromise: Promise<ViewersData> | null = null;

export async function fetchViewers(): Promise<ViewersData> {
  if (cached && Date.now() - cacheTime < CACHE_TTL) {
    return cached;
  }
  if (inflightPromise) {
    return inflightPromise;
  }
  inflightPromise = (async () => {
    try {
      const res = await axios.get('/atticus/admin/viewers');
      const body = res?.data?.body ?? res?.data;
      const data: ViewersData = {
        dashboard: body?.dashboard ?? [],
        quality_risk: body?.quality_risk ?? [],
        risk_control: body?.risk_control ?? [],
        eval_center: body?.eval_center ?? [],
        admin_mode: body?.admin_mode ?? [],
      };
      cached = data;
      cacheTime = Date.now();
      return data;
    } catch {
      return cached ?? { dashboard: [], quality_risk: [], risk_control: [], eval_center: [], admin_mode: [] };
    } finally {
      inflightPromise = null;
    }
  })();
  return inflightPromise;
}

export function clearViewersCache() {
  cached = null;
  cacheTime = 0;
}
