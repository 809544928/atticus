import { computed, defineComponent, PropType, ref, Teleport, watch } from 'vue';

import { hm, prioClass, sourceLabel } from '../helpers';
import { statusMeta } from '../types';
import type { TicketDetailItem, TicketEventItem } from '../types';

import ActionZone from './ActionZone';
import EventTimeline from './EventTimeline';
import ReportRenderer from './ReportRenderer';
import StatusPipeline from './StatusPipeline';
import VerifyResultPanel from './VerifyResultPanel';

/** 720px 详情抽屉：标题元信息 → 进度条 → 常驻操作区 → Tab(分析报告[默认]/事件流)。 */
export default defineComponent({
  name: 'TicketDrawer',
  props: {
    open: { type: Boolean, default: false },
    ticket: { type: Object as PropType<TicketDetailItem | null>, default: null },
    groupNameMap: { type: Object as PropType<Record<string, string>>, default: () => ({}) },
    busy: { type: Boolean, default: false },
    currentUserMail: { type: String, default: '' },
  },
  emits: ['close', 'confirm', 'reanalyze', 'falsePositive', 'manualVerify', 'setEffective'],
  setup(props, { emit }) {
    const tab = ref<'report' | 'verify' | 'timeline' | 'source'>('report');
    watch(
      () => props.ticket?.ticketId,
      () => {
        tab.value = 'report';
      },
    );

    /** 把事件流里 kind=verify 的事件单独抽出来，喂给 ReportRenderer 按版本分组展示。 */
    const verifyEvents = computed<TicketEventItem[]>(() =>
      (props.ticket?.events || []).filter((e) => e.kind === 'verify'),
    );

    /** 「工单信息」Tab：展示工单录入的原始结构化内容（描述/摘要/基础信息/证据/原始参数/SOP）。 */
    const renderSourceInfo = (t: TicketDetailItem) => {
      const sm = t.sourceMeta || {};
      const summary = typeof sm.summary === 'string' ? sm.summary : '';
      const links: string[] = Array.isArray(sm.evidence_links) ? sm.evidence_links : [];
      const payload: Record<string, any> =
        sm.source_payload && typeof sm.source_payload === 'object' ? sm.source_payload : {};
      const payloadEntries = Object.entries(payload).filter(
        ([, v]) => v !== null && v !== undefined && v !== '',
      );
      const sopEntries = (
        [['SOP', t.sop]] as [string, string | null | undefined][]
      ).filter(([, v]) => v);

      const blk = { marginBottom: '18px' };
      const h4 = { margin: '0 0 8px', fontSize: '13px', fontWeight: 600, color: 'var(--color-black)' };
      const desc = {
        margin: 0,
        fontSize: '13px',
        lineHeight: 1.75,
        color: 'var(--color-black)',
        whiteSpace: 'pre-wrap' as const,
        wordBreak: 'break-word' as const,
      };
      const rowS = {
        display: 'flex',
        gap: '12px',
        padding: '5px 0',
        fontSize: '13px',
        borderBottom: '1px solid var(--color-gray-light)',
      };
      const kS = { flex: '0 0 88px', color: 'var(--color-gray)' };
      const vS = { color: 'var(--color-black)', wordBreak: 'break-all' as const, flex: 1 };
      const row = (k: string, v: any) => (
        <div style={rowS} key={k}>
          <span style={kS}>{k}</span>
          <span style={vS}>{v}</span>
        </div>
      );

      return (
        <div class="atk-srcinfo">
          <div style={blk}>
            <h4 style={h4}>问题描述</h4>
            <p style={desc}>{t.description || '—'}</p>
          </div>
          {summary ? (
            <div style={blk}>
              <h4 style={h4}>摘要</h4>
              <p style={desc}>{summary}</p>
            </div>
          ) : null}
          <div style={blk}>
            <h4 style={h4}>基础信息</h4>
            {row('工单号', t.ticketId)}
            {row('来源', sourceLabel(t.source))}
            {row('优先级', t.priority)}
            {(() => {
              const start = sm.occurred_at || t.occurredAt;
              const end = sm.source_payload?.occurred_end_at;
              const text = start ? (end ? `${hm(start)} ~ ${hm(end)}` : hm(start)) : '—';
              return row('发生时间', text);
            })()}
            {row('创建时间', hm(t.createdAt) || '—')}
            {t.labels && t.labels.length ? row('标签', t.labels.join('、')) : null}
          </div>
          {links.length ? (
            <div style={blk}>
              <h4 style={h4}>证据链接</h4>
              {links.map((l) => (
                <div style={{ padding: '5px 0', fontSize: '13px' }} key={l}>
                  <a
                    href={l}
                    target="_blank"
                    rel="noreferrer"
                    style={{ color: 'var(--color-primary)', wordBreak: 'break-all' }}
                  >
                    {l}
                  </a>
                </div>
              ))}
            </div>
          ) : null}
          {payloadEntries.length ? (
            <div style={blk}>
              <h4 style={h4}>原始告警参数</h4>
              {payloadEntries.map(([k, v]) => row(k, String(v)))}
            </div>
          ) : null}
          {sopEntries.length ? (
            <div style={blk}>
              <h4 style={h4}>SOP</h4>
              {sopEntries.map(([k, v]) => row(k, v))}
            </div>
          ) : null}
        </div>
      );
    };

    return () => {
      const t = props.ticket;
      const sMeta = t ? statusMeta(t) : null;
      const occurredAt = t?.sourceMeta?.occurred_at || t?.occurredAt;
      const occurredEndAt = t?.sourceMeta?.source_payload?.occurred_end_at as string | undefined;
      const occurredText = occurredAt
        ? occurredEndAt
          ? `${hm(occurredAt)} ~ ${hm(occurredEndAt)}`
          : hm(occurredAt) || ''
        : hm(t?.createdAt) || '—';
      const groupName = t?.notifyGroup ? props.groupNameMap?.[t.notifyGroup] || t.notifyGroup : '';
      return (
        <Teleport to="body">
          <div class={`atk-ticket-scrim${props.open ? ' on' : ''}`} onClick={() => emit('close')} />
          <aside class={`atk-ticket-drawer${props.open ? ' on' : ''} ${sMeta?.cls || ''}`}>
            {t ? (
              <>
                <div class="dh">
                  <div class="top">
                    <div>
                      <div class="crumb">
                        {t.ticketId} · {sourceLabel(t.source)}
                      </div>
                      <h2>
                        <span class={prioClass(t.priority)} style={{ marginTop: '2px' }}>
                          {t.priority}
                        </span>
                        {t.title}
                      </h2>
                    </div>
                    <button class="x" onClick={() => emit('close')}>
                      ✕
                    </button>
                  </div>
                  <div class="dmeta">
                    <div>
                      状态<b style={{ color: `var(${sMeta?.token})` }}>{sMeta?.label}</b>
                    </div>
                    <div>
                      负责人<b>{t.ownerName ? `${t.ownerName}${t.ownerIsMe ? '（我）' : ''}` : '待分配'}</b>
                    </div>
                    <div>
                      通知组<b>{groupName || '—'}</b>
                    </div>
                    <div>
                      通知人
                      <b class="mono">
                        {t.notifyPersons && t.notifyPersons.length ? t.notifyPersons.join('、') : '—'}
                      </b>
                    </div>
                    <div>
                      发生于<b class="mono">{occurredText}</b>
                    </div>
                  </div>
                  <StatusPipeline status={t.status} events={t.events} />
                </div>

                <ActionZone
                  ticket={t}
                  busy={props.busy}
                  effectiveAnalysisEventId={t.effectiveAnalysisEventId || null}
                  hasAnalysisVersion={(t.analysisVersions || []).length > 0}
                  onConfirm={(note: string) =>
                    emit('confirm', { note, analysisEventId: t.effectiveAnalysisEventId || null })
                  }
                  onReanalyze={(note: string) => emit('reanalyze', note)}
                  onFalsePositive={(note: string) => emit('falsePositive', note)}
                  onManualVerify={(result: string) => emit('manualVerify', result)}
                />

                <div class="tabs">
                  <button class={tab.value === 'report' ? 'on' : ''} onClick={() => (tab.value = 'report')}>
                    分析报告
                  </button>
                  <button class={tab.value === 'verify' ? 'on' : ''} onClick={() => (tab.value = 'verify')}>
                    验证结果
                  </button>
                  <button class={tab.value === 'timeline' ? 'on' : ''} onClick={() => (tab.value = 'timeline')}>
                    事件流
                  </button>
                  <button class={tab.value === 'source' ? 'on' : ''} onClick={() => (tab.value = 'source')}>
                    工单信息
                  </button>
                </div>

                <div class="dbody">
                  {tab.value === 'report' ? (
                    <div class="pane">
                      <ReportRenderer
                        key={t.ticketId}
                        ticketId={t.ticketId}
                        title={t.title}
                        versions={t.analysisVersions || []}
                        effectiveEventId={t.effectiveAnalysisEventId || null}
                        status={t.status}
                        busy={props.busy}
                        currentUserMail={props.currentUserMail}
                        onSetEffective={(eventId: string) => emit('setEffective', eventId)}
                      />
                    </div>
                  ) : tab.value === 'verify' ? (
                    <div class="pane">
                      <VerifyResultPanel
                        key={t.ticketId}
                        ticketId={t.ticketId}
                        title={t.title}
                        versions={t.analysisVersions || []}
                        effectiveEventId={t.effectiveAnalysisEventId || null}
                        verifyEvents={verifyEvents.value}
                        currentUserMail={props.currentUserMail}
                      />
                    </div>
                  ) : tab.value === 'timeline' ? (
                    <div class="pane">
                      <EventTimeline events={t.events} groupNameMap={props.groupNameMap} currentUserMail={props.currentUserMail} />
                    </div>
                  ) : (
                    <div class="pane">{renderSourceInfo(t)}</div>
                  )}
                </div>
              </>
            ) : null}
          </aside>
        </Teleport>
      );
    };
  },
});
