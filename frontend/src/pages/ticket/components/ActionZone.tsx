import { defineComponent, PropType, ref, watch } from 'vue';

import type { TicketDetailItem } from '../types';

/**
 * 常驻处理操作区，随 status 变形：
 * - pending_confirm：确认已修复 / 重新分析 / 误报关闭 + 备注框
 * - pending_verify：POST CHECK 验证进度 + 人工判定按钮
 * - closed：已关闭横幅
 * - pending_analysis：分析中提示
 */
export default defineComponent({
  name: 'ActionZone',
  props: {
    ticket: { type: Object as PropType<TicketDetailItem>, required: true },
    busy: { type: Boolean, default: false },
    /** 当前生效分析版本 event_id；分析完成后会自动同步为最新版本，缺省时仍可确认。 */
    effectiveAnalysisEventId: { type: String as PropType<string | null>, default: null },
    hasAnalysisVersion: { type: Boolean, default: false },
  },
  emits: ['confirm', 'reanalyze', 'falsePositive', 'manualVerify'],
  setup(props, { emit }) {
    const note = ref('');
    watch(
      () => props.ticket?.ticketId,
      () => {
        note.value = '';
      },
    );

    const confirmZone = () => {
      const canConfirm = props.hasAnalysisVersion;
      return (
        <div class="actzone">
          <div class="az-head">
            <span class="ic" style={{ color: 'var(--color-warning)' }}>
              ⚡
            </span>
            <span class="ttl">待你确认</span>
            <span class="hint">按 fix_plan 修复完成后点确认，工单进入待验证</span>
          </div>
          <div class="az-body">
            <textarea
              placeholder="补充说明（可选）：如已手动执行回滚、需重点观察的指标…"
              value={note.value}
              onInput={(e: Event) => (note.value = (e.target as HTMLTextAreaElement).value)}
            />
            <div class="actbtns">
              <button
                class="btn btn-primary"
                disabled={props.busy || !canConfirm}
                title={canConfirm ? '' : '暂无可用的分析版本，请等待分析完成或重新分析'}
                onClick={() => emit('confirm', note.value)}
              >
                ✓ 确认已修复
              </button>
              <button class="btn btn-line" disabled={props.busy} onClick={() => emit('reanalyze', note.value)}>
                ↻ 重新分析
              </button>
              <button class="btn btn-danger-ghost" disabled={props.busy} onClick={() => emit('falsePositive', note.value)}>
                ⊘ 误报关闭
              </button>
            </div>
          </div>
        </div>
      );
    };

    const verifyZone = () => {
      const vs = props.ticket.verifyState;
      const pass = vs?.consecutivePass ?? 0;
      const need = vs?.consecutiveRequired ?? 3;
      const runs = vs?.runsExecuted ?? 0;
      const maxRuns = vs?.maxRuns ?? 12;
      const bars = Array.from({ length: need }, (_, i) => i < pass);
      return (
        <div class="actzone verify">
          <div class="az-head">
            <span class="ic" style={{ color: 'var(--color-verify)' }}>
              ⚙️
            </span>
            <span class="ttl">验证中 · POST CHECK 自动判定</span>
            <span class="hint">连续 {need} 次通过即自动关闭，也可人工提前判定</span>
          </div>
          <div class="az-body az-verify">
            <div class="actbtns" style={{ flexDirection: 'column', alignItems: 'stretch', gap: '8px' }}>
              <button class="btn btn-line" disabled={props.busy} onClick={() => emit('manualVerify', 'pass')}>
                ✓ 人工判定通过并关闭
              </button>
              <button class="btn btn-danger-ghost" disabled={props.busy} onClick={() => emit('manualVerify', 'fail')}>
                ↩ 验证不通过，退回待确认
              </button>
            </div>
            <div class="verify-card">
              <div class="lab">POST CHECK 验证进度</div>
              <div class="big">
                {pass} / {need}
              </div>
              <div class="vbar">
                {bars.map((on) => (
                  <i class={on ? 'pass' : ''} />
                ))}
              </div>
              <div class="vmeta2">
                <span>
                  连续通过 <b>{pass}</b>
                </span>
                <span>
                  已执行 <b>{runs}</b>/{maxRuns}
                </span>
              </div>
            </div>
          </div>
        </div>
      );
    };

    const closedZone = () => (
      <div class="actzone closed">
        <div class="az-head">
          <span class="ic" style={{ color: 'var(--color-success)' }}>
            ✓
          </span>
          <span class="ttl">已关闭</span>
        </div>
      </div>
    );

    const analysisZone = () => {
      if (props.ticket.analysisFailed) {
        return (
          <div class="actzone">
            <div class="az-head">
              <span class="ic" style={{ color: 'var(--color-error)' }}>⚠</span>
              <span class="ttl">分析失败</span>
              <span class="hint">
                {props.ticket.analysisFailedError
                  ? `原因：${props.ticket.analysisFailedError}`
                  : 'Atticus 分析过程异常，请点击重新分析'}
              </span>
            </div>
            <div class="az-body">
              <div class="actbtns">
                <button
                  class="btn btn-primary"
                  disabled={props.busy}
                  onClick={() => emit('reanalyze', '')}
                >
                  ↻ 重新分析
                </button>
              </div>
            </div>
          </div>
        );
      }
      return (
        <div class="actzone">
          <div class="az-head">
            <span class="ic" style={{ color: 'var(--color-info)' }}>
              ◌
            </span>
            <span class="ttl">分析中</span>
            <span class="hint">Atticus 正在自动分析根因，完成后将进入待确认</span>
          </div>
        </div>
      );
    };

    return () => {
      switch (props.ticket.status) {
        case 'pending_confirm':
          return confirmZone();
        case 'pending_verify':
          return verifyZone();
        case 'closed':
          return closedZone();
        default:
          return analysisZone();
      }
    };
  },
});
