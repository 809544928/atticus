import { ExclamationCircleOutlined, EyeOutlined } from '@ant-design/icons-vue';
import { Modal } from 'ant-design-vue';

import LifesaverResource from '@/resources/lifesaver';

import { experimentRunDetailPath } from '../routes';

const BLOCKING_STATUSES = new Set([
  'pending', 'running', 'waiting_review', 'cancelling',
]);

interface ActiveRunInfo {
  run_id: string;
  status: string;
  current_phase: string | null;
}

const STATUS_LABEL: Record<string, string> = {
  pending: '排队中',
  running: '运行中',
  waiting_review: '等待人审',
  cancelling: '取消中',
};

/** Look up whether this experiment currently has a non-terminal run.
 * Returns ``null`` when nothing is blocking (or when the lookup itself
 * fails — the backend is the final authority on edit conflicts). */
async function fetchActiveRun(experimentId: string): Promise<ActiveRunInfo | null> {
  if (!experimentId) return null;
  try {
    const res = await LifesaverResource.batchLastRuns({ experiment_ids: [experimentId] });
    const items = (res?.data?.body?.items ?? []) as Array<{
      experiment_id: string;
      last_run: any;
    }>;
    const item = items.find(it => it.experiment_id === experimentId);
    const lastRun = item?.last_run;
    if (!lastRun || !BLOCKING_STATUSES.has(lastRun.status)) return null;
    return {
      run_id: lastRun.run_id,
      status: lastRun.status,
      current_phase: lastRun.current_phase ?? null,
    };
  } catch {
    return null;
  }
}

/**
 * Pre-flight guard before navigating to the edit page. If the
 * experiment has an active (non-terminal) run, surface a Modal
 * explaining the situation with a "查看正在进行的 Run" CTA — and
 * short-circuit ``onProceed``. Otherwise fall through to ``onProceed``
 * (typically ``router.push(experimentEditPath(id))``).
 *
 * Spec §4.3 originally specced a full-page block card on the edit
 * route itself; UX feedback judged that to be heavy-handed for what
 * is essentially a precondition error. A Modal keeps the user's
 * edit intent in mind and lets them resolve the blocker without
 * losing context.
 */
export function guardEditWithActiveRun(
  experimentId: string,
  router: { push: (path: string) => void },
  onProceed: () => void,
): void {
  void fetchActiveRun(experimentId).then((active) => {
    if (!active) {
      onProceed();
      return;
    }
    const statusLabel = STATUS_LABEL[active.status] ?? active.status;
    const phase = active.current_phase ? ` · ${active.current_phase}` : '';
    Modal.confirm({
      title: '此实验有正在进行的 Run，无法编辑',
      icon: () => <ExclamationCircleOutlined style={{ color: 'var(--color-warning)' }} />,
      width: 460,
      content: () => (
        <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-black)', lineHeight: 1.7 }}>
          <div style={{ marginBottom: '8px' }}>
            <code
              style={{
                fontFamily: 'var(--font-mono)',
                fontSize: 'var(--text-xs)',
                background: '#F2F1F6',
                padding: '2px 8px',
                borderRadius: '4px',
              }}
            >{active.run_id}</code>
          </div>
          <div>
            当前状态：<strong>{statusLabel}{phase}</strong>
          </div>
          <div style={{ color: 'var(--color-gray)', marginTop: '8px' }}>
            请先取消该 Run，或等待其完成后再编辑。
          </div>
        </div>
      ),
      okText: '查看正在进行的 Run',
      okButtonProps: { icon: <EyeOutlined /> } as any,
      cancelText: '我知道了',
      onOk: () => router.push(experimentRunDetailPath(experimentId, active.run_id)),
    });
  });
}
