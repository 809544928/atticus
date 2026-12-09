import { defineComponent, PropType } from 'vue';

import { clock, eventLabel, eventStyle, sourceLabel } from '../helpers';
import type { TicketEventItem } from '../types';
import ReportFeedbackButtons from './ReportFeedbackButtons';

/** 事件流时间线。 */
export default defineComponent({
  name: 'EventTimeline',
  props: {
    events: { type: Array as PropType<TicketEventItem[]>, default: () => [] },
    /** 通知组 id → 名称映射（用于 notified 事件展示成名称而非裸 id）。 */
    groupNameMap: { type: Object as PropType<Record<string, string>>, default: () => ({}) },
    /** 当前登录用户邮箱（作为 feedbackBy 传给 /reports/{id}/feedback） */
    currentUserMail: { type: String, default: '' },
  },
  setup(props) {
    const groupName = (id?: string) => (id ? props.groupNameMap?.[id] || id : '');

    const describe = (e: TicketEventItem): string => {
      const p = e.payload || {};
      switch (e.kind) {
        case 'created':
          return p.source ? `来源 ${sourceLabel(p.source)}` : '工单创建';
        case 'transition':
          return `${p.from || ''} → ${p.to || ''}${p.reason ? ' · ' + p.reason : ''}`;
        case 'analysis':
          return `输出根因与 fix_plan${p.duration_ms ? ' · 耗时 ' + Math.round(p.duration_ms / 1000) + 's' : ''}`;
        case 'verify': {
          const r = p.result === 'pass' ? '通过' : p.result === 'fail' ? '未通过' : '暂无法判定';
          const prog = p.consecutive_pass != null ? `连续通过 ${p.consecutive_pass}/${p.consecutive_required}` : '';
          return `→ ${r}${prog ? ' · ' + prog : ''}`;
        }
        case 'notified':
          return `已通知 ${groupName(p.group_id)}${(p.user_ids || []).length ? ' / ' + (p.user_ids || []).join(',') : ''}`;
        case 'comment':
          return p.note || '';
        case 'writeback':
          return p.result ? String(p.result).slice(0, 120) : '已回写外部系统';
        case 'agent_started':
          return p.trace_id ? `trace ${String(p.trace_id).slice(0, 10)}…` : '';
        case 'agent_failed':
          return p.error ? `失败：${String(p.error).slice(0, 120)}` : '执行失败';
        default:
          return '';
      }
    };

    return () => (
      <div class="timeline">
        {(props.events || []).slice().reverse().map((e) => {
          const s = eventStyle(e.kind);
          const showFb = !!e.reportId && (e.kind === 'analysis' || e.kind === 'verify');
          return (
            <div class="tl" style={{ '--ec': s.edge } as any}>
              <div class="knob">
                <i />
              </div>
              <div class="when">{clock(e.createdAt)}</div>
              <div class="what">
                <span class="pill" style={{ background: s.pillBg, color: s.pillFg }}>
                  {e.kind}
                </span>
                <b>{eventLabel(e.kind)}</b>
                {describe(e) ? <span> · {describe(e)}</span> : null}
                {showFb ? (
                  <span style={{ marginLeft: '8px', verticalAlign: 'middle' }}>
                    <ReportFeedbackButtons
                      reportId={e.reportId}
                      feedback={e.reportFeedback}
                      currentUserMail={props.currentUserMail}
                    />
                  </span>
                ) : null}
              </div>
              {e.actor ? <div class="who">actor: {e.actor}</div> : null}
            </div>
          );
        })}
        {!(props.events || []).length ? (
          <div style={{ color: 'var(--color-gray)', fontSize: '13px' }}>暂无事件</div>
        ) : null}
      </div>
    );
  },
});
