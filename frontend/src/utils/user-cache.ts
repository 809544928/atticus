import { axios } from '@yqg/resource';

export interface CachedUser {
  mail: string;
  employeeNumber: string;
  name: string;
  [key: string]: any;
}

const CACHE_TTL = 10 * 60 * 1000; // 10 minutes

let cachedUser: CachedUser | null = null;
let cacheTime = 0;
let inflightPromise: Promise<CachedUser | null> | null = null;

function normalize(body: any): CachedUser | null {
  if (!body) return null;
  return {
    ...body,
    mail: (body.mail ?? body.email ?? '').trim(),
    employeeNumber: (body.employeeNumber ?? body.employee_number ?? '').trim(),
    name: (body.name ?? '').trim(),
  };
}

export async function fetchCurrentUser(): Promise<CachedUser | null> {
  if (cachedUser && Date.now() - cacheTime < CACHE_TTL) {
    return cachedUser;
  }
  if (inflightPromise) {
    return inflightPromise;
  }
  inflightPromise = (async () => {
    try {
      const res = await axios.get('/atticus/user/me');
      const body = res?.data?.body ?? res?.data;
      const user = normalize(body);
      if (user?.mail) {
        cachedUser = user;
        cacheTime = Date.now();
      }
      return user;
    } catch {
      return cachedUser;
    } finally {
      inflightPromise = null;
    }
  })();
  return inflightPromise;
}

export function clearUserCache() {
  cachedUser = null;
  cacheTime = 0;
}
