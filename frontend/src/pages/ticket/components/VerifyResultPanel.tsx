import { computed, defineComponent, onBeforeUnmount, onMounted, PropType, ref, Teleport } from 'vue';

import { renderMarkdown } from '@/pages/alert-analysis/markdown';

import { clock, hm } from '../helpers';
import type { AnalysisVersion, TicketEventItem } from '../types';
import ReportFeedbackButtons from './ReportFeedbackButtons';

/**
 * 「验证结果」Tab：按分析版本分组展示历轮 POST CHECK 验证报告。
 *
 * 数据关系：一个工单可有多个分析版本（重新分析产生），每个分析版本可绑定多轮验证。
 * 归属规则：verify 事件的 ``payload.analysis_event_id`` 命中即归到对应版本；
 * 历史 verify 事件没此字段，兜底归到当前生效版本并标注「历史」。
 *
 * 展示形态（每个版本组）：
 *  [v3 ★ 当前生效]  10:30 · agent xxx · 共 3 轮 ▾
 *    [#1 PASS 10:35] [#2 FAIL 10:45] [#3 PASS 10:55]   ← 横向 tab，点哪个看哪个
 *    ────────── 选中那轮的完整 markdown 报告 ──────────
 */
export default defineComponent({
  name: 'VerifyResultPanel',
  props: {
    ticketId: { type: String, default: '' },
    title: { type: String, default: '' },
    versions: { type: Array as PropType<AnalysisVersion[]>, default: () => [] },
    effectiveEventId: { type: String as PropType<string | null | undefined>, default: null },
    verifyEvents: { type: Array as PropType<TicketEventItem[]>, default: () => [] },
    currentUserMail: { type: String, default: '' },
  },
  setup(props) {
    // 默认折叠状态：生效版本默认展开，其他默认折叠（保留用户切换）
    const collapsed = ref<Record<string, boolean>>({});
    // 每个分组当前选中的验证轮次：groupKey(版本 eventId / 'historical') → run eventId
    const selectedRun = ref<Record<string, string>>({});
    // 当前全屏展示的 verify event id，空表示未全屏
    const fsEventId = ref<string>('');

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && fsEventId.value) {
        e.stopPropagation();
        fsEventId.value = '';
      }
    };
    onMounted(() => document.addEventListener('keydown', onKey, true));
    onBeforeUnmount(() => document.removeEventListener('keydown', onKey, true));

    const isCollapsed = (eventId: string) => {
      if (eventId in collapsed.value) return collapsed.value[eventId];
      return eventId !== props.effectiveEventId; // 非生效版本默认折叠
    };

    const toggleGroup = (eventId: string) => {
      collapsed.value = { ...collapsed.value, [eventId]: !isCollapsed(eventId) };
    };

    /** 一次性把 verify 事件按 analysis_event_id 分桶；未带字段的算「历史」（unbucketed）。 */
    const buckets = computed(() => {
      const map = new Map<string, TicketEventItem[]>();
      const historical: TicketEventItem[] = [];
      for (const v of props.versions) map.set(v.eventId, []);
      for (const e of props.verifyEvents || []) {
        const aid = (e.payload || {}).analysis_event_id as string | undefined;
        if (aid && map.has(aid)) {
          map.get(aid)!.push(e);
        } else if (!aid && props.effectiveEventId && map.has(props.effectiveEventId)) {
          // 历史 verify：归到当前生效版本（与 ReportRenderer 之前的兜底规则保持一致）
          map.get(props.effectiveEventId)!.push(e);
        } else {
          historical.push(e);
        }
      }
      // 每桶按 createdAt 升序（建表逻辑：#1 是最早的）
      for (const arr of map.values()) {
        arr.sort((a, b) => String(a.createdAt || '').localeCompare(String(b.createdAt || '')));
      }
      return { map, historical };
    });

    const resultClass = (r?: string) =>
      r === 'pass' ? 'pass' : r === 'fail' ? 'fail' : 'undecidable';

    const resultText = (r?: string) =>
      r === 'pass' ? 'PASS' : r === 'fail' ? 'FAIL' : 'UNDECIDABLE';

    const getReportText = (e: TicketEventItem) => {
      // 报告全文统一来自 reports 集合（后端已挂到 reportContent）；
      // 老链路里 summary 是一个短摘要，作为兜底显示。
      const p = e.payload || {};
      return (e.reportContent || '') || (p.summary as string | undefined) || '';
    };

    /** 取分组当前选中轮次的 eventId，未指定则默认最后一轮（最新）。 */
    const getSelectedRunId = (groupKey: string, runs: TicketEventItem[]) => {
      if (!runs.length) return '';
      const cached = selectedRun.value[groupKey];
      if (cached && runs.some((r) => r.eventId === cached)) return cached;
      return runs[runs.length - 1].eventId;
    };

    /** 横向 tab 条 + 选中轮次的完整报告。 */
    const renderRuns = (groupKey: string, runs: TicketEventItem[], emptyHint: string) => {
      if (!runs.length) {
        return <div class="vr-empty">{emptyHint}</div>;
      }
      const selId = getSelectedRunId(groupKey, runs);
      const cur = runs.find((r) => r.eventId === selId) || runs[runs.length - 1];
      const curReport = getReportText(cur);
      return (
        <>
          <div class="vr-tabs">
            {runs.map((e, idx) => {
              const r = (e.payload || {}).result as string | undefined;
              const on = e.eventId === selId;
              return (
                <button
                  key={e.eventId}
                  class={['vr-tab', resultClass(r), on && 'on'].filter(Boolean).join(' ')}
                  onClick={() => (selectedRun.value = { ...selectedRun.value, [groupKey]: e.eventId })}
                >
                  <span class="vno">#{idx + 1}</span>
                  <span class={`vresult ${resultClass(r)}`}>{resultText(r)}</span>
                  <span class="vtime">{hm(e.createdAt) || clock(e.createdAt)}</span>
                </button>
              );
            })}
          </div>
          {curReport ? (
            <div class="vr-body">
              <div class="atk-report">
                <div
                  style={{
                    position: 'absolute',
                    top: '14px',
                    right: '14px',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '8px',
                    zIndex: 2,
                  }}
                >
                  {cur.reportId ? (
                    <ReportFeedbackButtons
                      reportId={cur.reportId}
                      feedback={cur.reportFeedback}
                      currentUserMail={props.currentUserMail}
                    />
                  ) : null}
                  <button
                    class="fs-btn"
                    title="全屏阅读该验证报告"
                    style={{ position: 'static' }}
                    onClick={() => (fsEventId.value = cur.eventId)}
                  >
                    ⤢ 全屏
                  </button>
                </div>
                <div class="md" innerHTML={renderMarkdown(curReport)} />
              </div>
            </div>
          ) : (
            <div class="vr-body">
              <div style={{ color: 'var(--color-gray)', fontSize: '12px' }}>
                该轮验证未保留完整报告（历史数据）。
              </div>
            </div>
          )}
        </>
      );
    };

    const fsEvent = computed<TicketEventItem | null>(() => {
      if (!fsEventId.value) return null;
      return (props.verifyEvents || []).find((e) => e.eventId === fsEventId.value) || null;
    });
    const fsContext = computed<{ versionLabel: string; runIdx: number; total: number } | null>(() => {
      const ev = fsEvent.value;
      if (!ev) return null;
      const { map } = buckets.value;
      for (let i = 0; i < props.versions.length; i++) {
        const arr = map.get(props.versions[i].eventId) || [];
        const idx = arr.findIndex((e) => e.eventId === ev.eventId);
        if (idx >= 0) return { versionLabel: `v${i + 1}`, runIdx: idx + 1, total: arr.length };
      }
      return { versionLabel: '历史', runIdx: 1, total: 1 };
    });

    const renderBody = () => {
      const { map, historical } = buckets.value;
      return (
        <>
          {props.versions.map((v, i) => {
            const runs = map.get(v.eventId) || [];
            const eff = v.eventId === props.effectiveEventId;
            const folded = isCollapsed(v.eventId);
            const meta = v.meta || {};
            const metaParts: string[] = [];
            if (v.createdAt) metaParts.push(hm(v.createdAt));
            if (meta.agent) metaParts.push(`agent ${meta.agent}`);
            metaParts.push(`共 ${runs.length} 轮`);
            return (
              <div key={v.eventId} class={['vg', eff && 'eff', folded && 'folded'].filter(Boolean).join(' ')}>
                <div class="vg-head" onClick={() => toggleGroup(v.eventId)}>
                  <span class="vg-ver">v{i + 1}</span>
                  {eff ? <span class="vg-eff">★ 当前生效</span> : null}
                  <span class="vg-meta">{metaParts.join(' · ')}</span>
                  <span class="vg-toggle">{folded ? '▸' : '▾'}</span>
                </div>
                {!folded ? (
                  <div class="vg-body">
                    {renderRuns(
                      v.eventId,
                      runs,
                      eff
                        ? '该版本暂无验证记录，POST CHECK 触发后会在此展示。'
                        : '该版本未运行过 POST CHECK（验证只对当时的生效版本执行）。',
                    )}
                  </div>
                ) : null}
              </div>
            );
          })}

          {historical.length ? (
            <div class="vg">
              <div class="vg-head" style={{ cursor: 'default' }}>
                <span class="vg-ver" style={{ background: 'var(--color-off-white)', color: 'var(--color-gray)' }}>
                  历史
                </span>
                <span class="vg-meta">无法关联到任何分析版本 · 共 {historical.length} 轮</span>
              </div>
              <div class="vg-body">{renderRuns('__historical__', historical, '')}</div>
            </div>
          ) : null}
        </>
      );
    };

    return () => {
      const { historical } = buckets.value;
      const hasAny = props.versions.length > 0 || historical.length > 0;
      if (!hasAny) {
        return (
          <div class="atk-verify-panel">
            <div class="vr-empty">暂无验证记录。工单进入「待验证」并触发 POST CHECK 后会在此展示。</div>
          </div>
        );
      }

      const ev = fsEvent.value;
      const ctx = fsContext.value;
      const fsReport = ev ? getReportText(ev) : '';
      return (
        <>
          <div class="atk-verify-panel">{renderBody()}</div>

          {ev ? (
            <Teleport to="body">
              <div
                class="atk-fsmask"
                onClick={(e: MouseEvent) => {
                  if ((e.target as HTMLElement).classList.contains('atk-fsmask')) fsEventId.value = '';
                }}
              >
                <div class="atk-fsview">
                  <div class="fs-top">
                    <div>
                      <div class="pj">
                        {props.ticketId} · 验证结果
                        {ctx ? ` · ${ctx.versionLabel} · #${ctx.runIdx}/${ctx.total}` : ''}
                        {' · '}
                        {hm(ev.createdAt) || clock(ev.createdAt)}
                      </div>
                    </div>
                    <h2>{props.title}</h2>
                    <div class="fs-actions">
                      {ev.reportId ? (
                        <ReportFeedbackButtons
                          reportId={ev.reportId}
                          feedback={ev.reportFeedback}
                          currentUserMail={props.currentUserMail}
                        />
                      ) : null}
                      <button class="x" onClick={() => (fsEventId.value = '')}>
                        ✕
                      </button>
                    </div>
                  </div>
                  <div class="fs-scroll">
                    <div class="atk-report">
                      <div class="md" innerHTML={renderMarkdown(fsReport)} />
                    </div>
                  </div>
                </div>
              </div>
            </Teleport>
          ) : null}
        </>
      );
    };
  },
});
