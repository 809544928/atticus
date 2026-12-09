import { computed, defineComponent, onBeforeUnmount, onMounted, PropType, ref, Teleport, watch } from 'vue';

import { renderMarkdown } from '@/pages/alert-analysis/markdown';

import type { AnalysisVersion } from '../types';
import ReportFeedbackButtons from './ReportFeedbackButtons';

/**
 * 分析报告渲染 + 多版本切换 + 「设为生效版本」。
 *
 * 关键交互：
 * - 顶部版本切换条 v1 v2 v3…，带 ★ 标识当前生效版本；点击切换查看，仅本地状态，不会改服务端。
 * - 「设为生效版本」按钮：仅 pending_confirm 且选中版本非当前生效时启用，emit 'setEffective(eventId)'。
 *   后端会把 verify_state.analysis_event_id 锁定为该版本，后续 POST CHECK / 回写都基于此版本。
 *
 * 注：「验证报告」已拆为独立 Tab（VerifyResultPanel），不再嵌入本组件。
 */
export default defineComponent({
  name: 'ReportRenderer',
  props: {
    ticketId: { type: String, default: '' },
    title: { type: String, default: '' },
    versions: { type: Array as PropType<AnalysisVersion[]>, default: () => [] },
    effectiveEventId: { type: String as PropType<string | null | undefined>, default: null },
    status: { type: String, default: '' },
    busy: { type: Boolean, default: false },
    currentUserMail: { type: String, default: '' },
  },
  emits: ['setEffective'],
  setup(props, { emit }) {
    const fsOpen = ref(false);
    const selectedEventId = ref<string>('');

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && fsOpen.value) {
        e.stopPropagation();
        fsOpen.value = false;
      }
    };
    onMounted(() => document.addEventListener('keydown', onKey, true));
    onBeforeUnmount(() => document.removeEventListener('keydown', onKey, true));

    const pickDefault = () => {
      if (!props.versions.length) return '';
      if (props.effectiveEventId && props.versions.some((v) => v.eventId === props.effectiveEventId)) {
        return props.effectiveEventId;
      }
      return props.versions[props.versions.length - 1].eventId;
    };

    selectedEventId.value = pickDefault();

    watch(
      () => [props.ticketId, props.versions.map((v) => v.eventId).join(','), props.effectiveEventId],
      () => {
        if (!props.versions.some((v) => v.eventId === selectedEventId.value)) {
          selectedEventId.value = pickDefault();
        }
      },
    );

    const current = computed<AnalysisVersion | null>(
      () => props.versions.find((v) => v.eventId === selectedEventId.value) || null,
    );

    const isEffective = computed(
      () => !!props.effectiveEventId && selectedEventId.value === props.effectiveEventId,
    );

    const canSetEffective = computed(
      () => props.status === 'pending_confirm' && !!selectedEventId.value && !isEffective.value,
    );

    const metaFoot = () => {
      const m = current.value?.meta || {};
      const parts: string[] = [];
      if (m.agent) parts.push(`agent ${m.agent}`);
      if (m.traceId) parts.push(`trace ${String(m.traceId).slice(0, 10)}…`);
      if (m.durationMs) parts.push(`耗时 ${Math.round(m.durationMs / 1000)}s`);
      if (!parts.length) return null;
      return (
        <div class="meta-foot">
          分析由 Atticus 自动生成 · {parts.join(' · ')}。以上为 AI 建议，执行前请结合现场判断。
        </div>
      );
    };

    const reportBody = () => {
      const v = current.value;
      if (!v || !v.report) {
        return (
          <div class="md" style={{ color: 'var(--color-gray)', padding: '20px 0' }}>
            暂无分析报告，Agent 分析完成后将在此展示。
          </div>
        );
      }
      return (
        <>
          <div class="md" innerHTML={renderMarkdown(v.report)} />
          {metaFoot()}
        </>
      );
    };

    const versionLabel = (idx: number) => `v${idx + 1}`;

    const renderVersions = () => {
      if (!props.versions.length) return null;
      const sel = selectedEventId.value;
      return (
        <div class="atk-versions">
          <span class="lbl">分析报告版本</span>
          <div class="vpills">
            {props.versions.map((v, i) => {
              const on = v.eventId === sel;
              const eff = v.eventId === props.effectiveEventId;
              return (
                <button
                  key={v.eventId}
                  class={['vp', on && 'on'].filter(Boolean).join(' ')}
                  title={`创建于 ${v.createdAt || ''}${eff ? ' · 当前生效版本' : ''}`}
                  onClick={() => (selectedEventId.value = v.eventId)}
                >
                  {versionLabel(i)}
                  {eff ? <span class="star">★</span> : null}
                </button>
              );
            })}
          </div>
          {isEffective.value ? (
            <span class="veff-tag">当前生效版本</span>
          ) : props.status === 'pending_confirm' ? (
            <button
              class="veff-cta"
              disabled={!canSetEffective.value || props.busy}
              onClick={() => emit('setEffective', selectedEventId.value)}
            >
              设为生效版本
            </button>
          ) : null}
          {current.value?.reportId ? (
            <span class="vfb-slot">
              <ReportFeedbackButtons
                reportId={current.value.reportId}
                feedback={current.value.reportFeedback}
                currentUserMail={props.currentUserMail}
              />
            </span>
          ) : null}
        </div>
      );
    };

    return () => (
      <>
        <div class="atk-report">
          {current.value?.report ? (
            <button class="fs-btn" title="全屏阅读" onClick={() => (fsOpen.value = true)}>
              ⤢ 全屏
            </button>
          ) : null}
          {renderVersions()}
          {reportBody()}
        </div>

        {fsOpen.value ? (
          <Teleport to="body">
            <div
              class="atk-fsmask"
              onClick={(e: MouseEvent) => {
                if ((e.target as HTMLElement).classList.contains('atk-fsmask')) fsOpen.value = false;
              }}
            >
              <div class="atk-fsview">
                <div class="fs-top">
                  <div>
                    <div class="pj">
                      {props.ticketId} · 分析报告
                      {current.value
                        ? ` · ${versionLabel(props.versions.findIndex((v) => v.eventId === selectedEventId.value))}`
                        : ''}
                    </div>
                  </div>
                  <h2>{props.title}</h2>
                  <div class="fs-actions">
                    {current.value?.reportId ? (
                      <ReportFeedbackButtons
                        reportId={current.value.reportId}
                        feedback={current.value.reportFeedback}
                        currentUserMail={props.currentUserMail}
                      />
                    ) : null}
                    <button class="x" onClick={() => (fsOpen.value = false)}>
                      ✕
                    </button>
                  </div>
                </div>
                <div class="fs-scroll">
                  <div class="atk-report">{reportBody()}</div>
                </div>
              </div>
            </div>
          </Teleport>
        ) : null}
      </>
    );
  },
});
