import { useInterceptor } from '@/hooks/use-interceptor';
import ChidoriWeb from '@/resources/chidori-web';
import User from '@/resources/user';
import { fetchCurrentUser } from '@/utils/user-cache';
import { fetchViewers } from '@/utils/viewers-cache';
import { ILayoutConfigProps } from '@yqg/max';

import {
  AlertOutlined,
  AppstoreAddOutlined,
  AppstoreOutlined,
  DashboardOutlined,
  DatabaseOutlined,
  ExperimentOutlined,
  FileTextOutlined,
  MessageOutlined,
  SafetyCertificateOutlined,
  ScheduleOutlined,
  SmileOutlined,
  RocketOutlined,
  ToolOutlined,
} from '@ant-design/icons-vue';

const CHUNK_LOAD_ERROR_KEY = 'atticus_chunk_load_retry';
const RISK_CONTROL_SHOW_CLASS = 'atticus-show-risk-control';
const EVAL_CENTER_SHOW_CLASS = 'atticus-show-eval-center';

function isChunkLoadError(event: PromiseRejectionEvent): boolean {
  const msg = event.reason?.message ?? String(event.reason ?? '');
  return (
    typeof msg === 'string' &&
    (msg.includes('Failed to fetch dynamically imported module') ||
      msg.includes('Loading chunk') ||
      msg.includes('Loading CSS chunk') ||
      msg.includes('ChunkLoadError'))
  );
}

function initChunkLoadErrorHandler(): void {
  if (typeof window === 'undefined') return;
  window.addEventListener('unhandledrejection', (event: PromiseRejectionEvent) => {
    if (!isChunkLoadError(event)) return;
    event.preventDefault();
    event.stopPropagation();
    const retried = sessionStorage.getItem(CHUNK_LOAD_ERROR_KEY);
    if (retried === '1') {
      sessionStorage.removeItem(CHUNK_LOAD_ERROR_KEY);
      alert(
        '页面资源加载失败，可能是新版本已发布。请手动刷新页面（Ctrl+F5 或 Cmd+Shift+R 强制刷新）后再试。',
      );
      return;
    }
    sessionStorage.setItem(CHUNK_LOAD_ERROR_KEY, '1');
    window.location.reload();
  });
}

initChunkLoadErrorHandler();

if (typeof document !== 'undefined') {
  const link = document.querySelector<HTMLLinkElement>('link[rel~="icon"]') ?? document.createElement('link');
  link.rel = 'icon';
  link.href = '/images/shocked-duck.gif';
  if (!link.parentNode) document.head.appendChild(link);
}

function initMenuGuards(): void {
  if (typeof document === 'undefined') return;

  Promise.all([
    fetchCurrentUser().catch(() => null),
    fetchViewers().catch(() => ({ dashboard: [], quality_risk: [], risk_control: [], eval_center: [], admin_mode: [] })),
  ]).then(([user, viewers]) => {
    const employeeNumber = (user?.employeeNumber ?? '').toString().trim();
    if (!employeeNumber) return;

    const isRiskControlViewer = viewers.risk_control.some(
      (id: string) => (id || '').trim() === employeeNumber,
    );
    const isEvalCenterViewer = viewers.eval_center.some(
      (id: string) => { const v = (id || '').trim(); return v.toUpperCase() === 'ALL' || v === employeeNumber; },
    );

    if (isRiskControlViewer) document.body.classList.add(RISK_CONTROL_SHOW_CLASS);
    if (isEvalCenterViewer) document.body.classList.add(EVAL_CENTER_SHOW_CLASS);
  });
}

initMenuGuards();

export const getLayoutConfig: ILayoutConfigProps = () => {
  return {
    component: {
      LayoutHeaderOther: () => import('@/components/HeaderOther'),
    },
    iconMap: {
      AlertOutlined,
      AppstoreAddOutlined,
      AppstoreOutlined,
      DashboardOutlined,
      DatabaseOutlined,
      ExperimentOutlined,
      FileTextOutlined,
      MessageOutlined,
      SafetyCertificateOutlined,
      ScheduleOutlined,
      SmileOutlined,
      RocketOutlined,
      ToolOutlined,
    },
    hook: {
      useInterceptor,
    },
    resource: {
      User,
      ChidoriWeb,
    },
  };
};
