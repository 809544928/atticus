import { defineComponent, PropType } from 'vue';

import { hm } from '../helpers';
import type { TicketEventItem, TicketStatus } from '../types';

/** 4 段状态流转进度条：已完成段填实，当前段脉动。 */

const STEPS: { key: TicketStatus; cap: string; sub: string; sc: string }[] = [
  { key: 'pending_analysis', cap: '分析中', sub: '分析', sc: 'var(--color-info)' },
  { key: 'pending_confirm', cap: '待确认', sub: '确认', sc: 'var(--color-warning)' },
  { key: 'pending_verify', cap: '待验证', sub: 'POST CHECK', sc: 'var(--color-verify)' },
  { key: 'closed', cap: '已关闭', sub: '完成', sc: 'var(--color-success)' },
];

// 状态 → 进度索引（当前所处段）
const STAGE_INDEX: Record<TicketStatus, number> = {
  pending_analysis: 0,
  pending_confirm: 1,
  pending_verify: 2,
  closed: 3,
};

export default defineComponent({
  name: 'StatusPipeline',
  props: {
    status: { type: String as PropType<TicketStatus>, required: true },
    events: { type: Array as PropType<TicketEventItem[]>, default: () => [] },
  },
  setup(props) {
    const stepTime = (key: TicketStatus): string => {
      // 取与该阶段相关的事件时间作为副标题
      const evts = props.events || [];
      if (key === 'pending_analysis') {
        const e = evts.find((x) => x.kind === 'analysis');
        return e?.createdAt ? hm(e.createdAt) : '';
      }
      if (key === 'closed') {
        const e = [...evts].reverse().find((x) => x.kind === 'transition' && x.payload?.to === 'closed');
        return e?.createdAt ? hm(e.createdAt) : '';
      }
      const e = [...evts].reverse().find((x) => x.kind === 'transition' && x.payload?.to === key);
      return e?.createdAt ? hm(e.createdAt) : '';
    };

    return () => {
      const cur = STAGE_INDEX[props.status];
      return (
        <div class="pipeline">
          {STEPS.map((s, i) => {
            const done = i < cur || props.status === 'closed';
            const isCur = i === cur && props.status !== 'closed';
            const cls = `step${done ? ' done' : ''}${isCur ? ' cur' : ''}`;
            const fillWidth = i < cur ? '100%' : isCur ? '50%' : '0';
            const t = stepTime(s.key);
            const subText = isCur ? '当前' : done ? t || s.sub : s.sub;
            return (
              <div class={cls} style={{ '--sc': s.sc } as any}>
                {i < STEPS.length - 1 ? (
                  <div class="connector">
                    <i style={{ width: fillWidth, '--clr': s.sc } as any} />
                  </div>
                ) : null}
                <div class="knob">{done ? '✓' : i + 1}</div>
                <div class="cap">
                  {s.cap}
                  <small>{subText || '—'}</small>
                </div>
              </div>
            );
          })}
        </div>
      );
    };
  },
});
