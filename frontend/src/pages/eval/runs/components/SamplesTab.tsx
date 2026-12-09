import { ReloadOutlined } from '@ant-design/icons-vue';
import { Button, Input, InputNumber, Select, Spin, Table, Tooltip } from 'ant-design-vue';
import { computed, defineComponent, onMounted, ref, watch, type PropType } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import LifesaverResource from '@/resources/lifesaver';

import SampleDrawer, { type SampleDrawerRef } from '../../components/SampleDrawer';
import StatusChip from '../../components/StatusChip';

interface RunSampleScore {
  evaluator_id: string;
  evaluator_kind: string;
  score_name: string;
  score_data_type: string;
  is_calibrator: boolean;
  value: boolean | number | string | null;
  has_error: boolean;
  label: string | null;
}

interface RunSampleSummary {
  sample_id: string;
  record_id: string;
  record_start_time: string | null;
  tags: string[];
  scores: RunSampleScore[];
  disagreement_evaluator_ids: string[];
  has_any_error: boolean;
}

interface RunSamplesCounts {
  total: number;
  error: number;
  disagreement: number;
}

interface RunSamplesResponse {
  items: RunSampleSummary[];
  counts: RunSamplesCounts;
  limit: number;
  offset: number;
}

const DATA_TYPE_LABEL: Record<string, string> = {
  boolean: '布尔',
  categorical: '分类',
  numeric: '数值',
  text: '文本',
};

interface AgreementSpec {
  primary_evaluator_id: string;
  calibrator_evaluator_id: string;
}

/** Filterable evaluator candidate (primary or calibrator) — drives the
 * "评估器/校准器" + value cascade in the secondary filter row. */
interface EvaluatorOption {
  evaluatorId: string;
  name: string;
  isCalibrator: boolean;
  dataType: string;
  labels: string[];   // [] when not boolean/categorical
}

const PAGE_SIZE = 50;

/** Build the cascading evaluator options for the toolbar — covers BOTH
 * primaries and calibrators so the user can pin filters to either side
 * (the previous version only listed primaries). Boolean/categorical
 * evaluators expose their value list; numeric/text get an empty
 * ``labels`` so the secondary value-select is hidden. */
function buildEvaluatorOptions(spec: any): EvaluatorOption[] {
  if (!spec) return [];
  const acc: EvaluatorOption[] = [];
  const visit = (list: any[] | undefined, isCalibrator: boolean) => {
    for (const ev of (list ?? [])) {
      if (!ev) continue;
      const dt: string = ev?.score_schema?.data_type ?? '';
      let labels: string[] = [];
      if (dt === 'boolean') labels = ['true', 'false'];
      else if (dt === 'categorical') {
        labels = (ev?.score_schema?.categories ?? []).filter((c: string) => !!c);
      }
      acc.push({
        evaluatorId: ev.evaluator_id,
        name: ev.name || ev.evaluator_id,
        isCalibrator,
        dataType: dt,
        labels,
      });
    }
  };
  visit(spec.evaluators, false);
  visit(spec.calibrators, true);
  return acc;
}

export default defineComponent({
  name: 'SamplesTab',
  props: {
    runId: { type: String, required: true },
    spec: { type: Object as PropType<any>, required: true },
  },
  setup(props) {
    const route = useRoute();
    const router = useRouter();

    // Filter state — initially seeded from URL query.
    const evaluatorFilter = ref<string | undefined>(
      typeof route.query.evaluator === 'string' ? route.query.evaluator : undefined,
    );
    const labelFilter = ref<string | undefined>(
      typeof route.query.label === 'string' ? route.query.label : undefined,
    );
    /** Numeric comparison: ``value_op`` (e.g. ``>=``) + ``value_num``.
     * Both must be set to take effect. The UI only exposes them after
     * the user picks a numeric evaluator. */
    const valueOpFilter = ref<string | undefined>(
      typeof route.query.value_op === 'string' ? route.query.value_op : undefined,
    );
    const valueNumFilter = ref<number | undefined>(
      typeof route.query.value_num === 'string' && route.query.value_num !== ''
        ? Number(route.query.value_num)
        : undefined,
    );
    const sampleIdFilter = ref<string>(
      typeof route.query.sample_id === 'string' ? route.query.sample_id : '',
    );
    const recordIdFilter = ref<string>(
      typeof route.query.record_id === 'string' ? route.query.record_id : '',
    );

    const data = ref<RunSamplesResponse | null>(null);
    const loading = ref(false);
    const currentPage = ref(1);

    // Drawer state — driven by row clicks + sample_id deeplink.
    const drawerOpen = ref(false);
    const drawerIndex = ref(0);

    const evaluatorOptions = computed<EvaluatorOption[]>(
      () => buildEvaluatorOptions(props.spec),
    );

    const selectedEvaluator = computed<EvaluatorOption | undefined>(
      () => evaluatorOptions.value.find(o => o.evaluatorId === evaluatorFilter.value),
    );

    const calibratorPairs = computed<AgreementSpec[]>(() => {
      const ag = props.spec?.result_spec?.agreements ?? [];
      return ag.map((a: any) => ({
        primary_evaluator_id: a.primary_evaluator_id,
        calibrator_evaluator_id: a.calibrator_evaluator_id,
      }));
    });

    const evaluatorNames = computed<Record<string, string>>(() => {
      const m: Record<string, string> = {};
      for (const ev of (props.spec?.evaluators ?? [])) {
        if (!ev) continue;
        m[ev.evaluator_id] = ev.name || ev.evaluator_id;
      }
      for (const ev of (props.spec?.calibrators ?? [])) {
        if (!ev) continue;
        m[ev.evaluator_id] = ev.name || ev.evaluator_id;
      }
      return m;
    });

    const load = async () => {
      loading.value = true;
      try {
        const params: Record<string, any> = {
          limit: PAGE_SIZE,
          offset: (currentPage.value - 1) * PAGE_SIZE,
        };
        if (evaluatorFilter.value) params.evaluator_id = evaluatorFilter.value;
        if (labelFilter.value) params.label = labelFilter.value;
        if (
          evaluatorFilter.value
          && valueOpFilter.value
          && valueNumFilter.value !== undefined
          && valueNumFilter.value !== null
          && !Number.isNaN(valueNumFilter.value)
        ) {
          params.value_op = valueOpFilter.value;
          params.value_num = valueNumFilter.value;
        }
        if (sampleIdFilter.value.trim()) params.sample_id = sampleIdFilter.value.trim();
        if (recordIdFilter.value.trim()) params.record_id = recordIdFilter.value.trim();

        // Path placeholder ``:runId`` must live inside ``params`` when
        // ``params`` is present. See detail.tsx for the @yqg/resource
        // quirk this works around.
        const res = await LifesaverResource.listRunSamples({
          params: { runId: props.runId, ...params },
        });
        data.value = (res?.data?.body || null) as RunSamplesResponse | null;
      } catch {
        // ignore
      } finally {
        loading.value = false;
      }
    };

    onMounted(() => {
      // If the URL came in with ?sample_id=...&tab=samples, auto-open
      // the drawer once data arrives. Spec §4.5.4: Report Tab chips
      // navigate here with sample_id set.
      void load().then(() => {
        if (sampleIdFilter.value && data.value?.items?.length) {
          const idx = data.value.items.findIndex(it => it.sample_id === sampleIdFilter.value);
          if (idx >= 0) {
            drawerIndex.value = idx;
            drawerOpen.value = true;
          }
        }
      });
    });

    // Reset to page 1 whenever a non-pagination filter changes — without
    // this an existing ``currentPage = 5`` carried over from a previous
    // filter would request page 5 of the new (often much smaller)
    // result set, returning empty pages and looking like "filter not
    // working".
    watch(
      [
        evaluatorFilter,
        labelFilter,
        valueOpFilter,
        valueNumFilter,
        sampleIdFilter,
        recordIdFilter,
      ],
      () => {
        if (currentPage.value !== 1) currentPage.value = 1;
      },
    );

    // Reload when filters change. Side-effect: also sync URL so refresh
    // / share preserves state (spec §4.5.4 cross-tab contract).
    watch(
      [
        evaluatorFilter,
        labelFilter,
        valueOpFilter,
        valueNumFilter,
        sampleIdFilter,
        recordIdFilter,
        currentPage,
      ],
      () => {
        void load();
        const q = { ...route.query, tab: 'samples' };
        if (evaluatorFilter.value) q.evaluator = evaluatorFilter.value;
        else delete q.evaluator;
        if (labelFilter.value) q.label = labelFilter.value;
        else delete q.label;
        if (valueOpFilter.value) q.value_op = valueOpFilter.value;
        else delete q.value_op;
        if (
          valueNumFilter.value !== undefined
          && valueNumFilter.value !== null
          && !Number.isNaN(valueNumFilter.value)
        ) {
          q.value_num = String(valueNumFilter.value);
        } else {
          delete q.value_num;
        }
        if (sampleIdFilter.value) q.sample_id = sampleIdFilter.value;
        else delete q.sample_id;
        if (recordIdFilter.value) q.record_id = recordIdFilter.value;
        else delete q.record_id;
        // ``has_disagreement`` is intentionally not synced — the filter
        // was retired (toolbar Switch + table column removed); strip
        // any leftover value from old deeplinks.
        delete q.has_disagreement;
        router.replace({ ...route, query: q });
      },
    );

    /** When the user changes evaluator (or clears it), clear value
     * filters that no longer apply — otherwise stale ``value_op`` /
     * ``value_num`` from a numeric evaluator would silently leak
     * across to a boolean / categorical evaluator and the backend
     * would just ignore them, hiding the bug. */
    watch(evaluatorFilter, () => {
      labelFilter.value = undefined;
      valueOpFilter.value = undefined;
      valueNumFilter.value = undefined;
    });

    const samples = computed<SampleDrawerRef[]>(() =>
      (data.value?.items ?? []).map(it => ({ run_id: props.runId, sample_id: it.sample_id })),
    );

    const tableRows = computed(() => data.value?.items ?? []);

    const onRowClick = (record: RunSampleSummary) => {
      const idx = samples.value.findIndex(s => s.sample_id === record.sample_id);
      drawerIndex.value = idx >= 0 ? idx : 0;
      drawerOpen.value = true;
    };

    /** Stringify a typed score value for the table cell. ``label`` is
     * already populated for boolean/categorical; numeric needs
     * ``.toFixed(2)``. */
    const formatScoreValue = (s: RunSampleScore): string => {
      if (s.has_error) return '错误';
      if (s.label != null) return s.label;
      if (s.value == null) return '—';
      if (typeof s.value === 'number') return s.value.toFixed(2);
      return String(s.value);
    };

    const scoreChipKind = (s: RunSampleScore): string => {
      if (s.has_error) return 'error';
      if (s.score_data_type === 'boolean') return s.value ? 'success' : 'error';
      if (s.score_data_type === 'categorical') return 'info';
      return 'neutral';
    };

    /** Score column — single inline line per score:
     *
     *   [评/校] 名字 · 类型 · score_name → [value]
     *
     * Each line stays compact (one row, no nested cards), and multiple
     * scores stack vertically. Long evaluator names truncate within
     * the line with a tooltip for the full name. */
    const renderScoreCell = (record: RunSampleSummary) => {
      if (record.scores.length === 0) {
        return <span style={{ color: 'var(--color-gray)', fontSize: '12px' }}>—</span>;
      }
      // Primaries first, calibrators second — read-order matches
      // logical importance.
      const ordered = [
        ...record.scores.filter(s => !s.is_calibrator),
        ...record.scores.filter(s => s.is_calibrator),
      ];
      const dotStyle = { color: 'var(--color-gray)', fontSize: '11px' } as const;
      return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
          {ordered.map((s) => {
            const name = evaluatorNames.value[s.evaluator_id] || s.evaluator_id;
            const dtLabel = DATA_TYPE_LABEL[s.score_data_type] ?? s.score_data_type;
            // Single-letter role marker — minimal visual weight.
            const roleBadge = (
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  width: '18px',
                  height: '18px',
                  borderRadius: '4px',
                  fontSize: '11px',
                  fontWeight: 600,
                  flexShrink: 0,
                  background: s.is_calibrator ? 'rgba(255,149,0,0.14)' : 'rgba(108,92,231,0.12)',
                  color: s.is_calibrator ? '#C26900' : 'var(--color-primary)',
                }}
              >{s.is_calibrator ? '校' : '评'}</span>
            );
            return (
              <div
                key={`${s.evaluator_id}_${s.is_calibrator}`}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: '6px',
                  fontSize: '12px',
                  lineHeight: '20px',
                  flexWrap: 'wrap',
                }}
              >
                <Tooltip title={s.is_calibrator ? '校准器' : '评估器'}>
                  {roleBadge}
                </Tooltip>
                <Tooltip title={s.evaluator_id} placement="topLeft">
                  <span
                    style={{
                      color: 'var(--color-black)',
                      fontWeight: 500,
                      whiteSpace: 'nowrap',
                    }}
                  >{name}</span>
                </Tooltip>
                <span style={dotStyle}>·</span>
                <span style={{ color: 'var(--color-gray)' }}>{dtLabel}</span>
                {s.score_name && (
                  <>
                    <span style={dotStyle}>·</span>
                    <code
                      style={{
                        fontFamily: 'var(--font-mono)',
                        fontSize: '11px',
                        color: 'var(--color-gray)',
                        whiteSpace: 'nowrap',
                      }}
                    >{s.score_name}</code>
                  </>
                )}
                <span style={{ ...dotStyle, marginLeft: '2px' }}>→</span>
                <StatusChip kind={scoreChipKind(s) as any}>
                  {formatScoreValue(s)}
                </StatusChip>
              </div>
            );
          })}
        </div>
      );
    };

    /** Truncate identifier strings to a fixed-width display while
     * keeping the full value reachable via Tooltip. Sample/record IDs
     * are typically 12–24 chars; clamp to 16 so the column stays tidy. */
    const renderIdCell = (text: string) => (
      <Tooltip title={text} placement="topLeft">
        <code style={{ fontFamily: 'ui-monospace, monospace', fontSize: '12px' }}>
          {text.length > 16 ? `${text.slice(0, 16)}…` : text}
        </code>
      </Tooltip>
    );

    const columns = [
      {
        title: 'Sample ID',
        dataIndex: 'sample_id',
        key: 'sample_id',
        width: 180,
        customRender: ({ text }: { text: string }) => renderIdCell(text),
      },
      {
        title: 'Record ID',
        dataIndex: 'record_id',
        key: 'record_id',
        width: 180,
        customRender: ({ text }: { text: string }) => renderIdCell(text),
      },
      {
        title: '标签',
        dataIndex: 'tags',
        key: 'tags',
        width: 180,
        customRender: ({ text }: { text: string[] | null }) => {
          if (!text || text.length === 0) {
            return <span style={{ color: 'var(--color-gray)', fontSize: '12px' }}>—</span>;
          }
          // Show up to 3 tags inline; the rest collapse into a +N chip
          // with the full list in a tooltip — typical sample tag count
          // sits at 1-2 so this rarely triggers.
          const head = text.slice(0, 3);
          const rest = text.slice(3);
          return (
            <span style={{ display: 'inline-flex', gap: '4px', flexWrap: 'wrap' }}>
              {head.map(t => (
                <StatusChip key={t} kind="neutral">{t}</StatusChip>
              ))}
              {rest.length > 0 && (
                <Tooltip title={rest.join('、')}>
                  <span><StatusChip kind="neutral">+{rest.length}</StatusChip></span>
                </Tooltip>
              )}
            </span>
          );
        },
      },
      {
        title: '评分',
        key: 'scores',
        // No fixed width and no ``ellipsis`` — the cell lays out as
        // mini-cards with flex-wrap, so the column simply absorbs
        // whatever space is left after the sibling fixed columns.
        // Names that overflow a card truncate with a tooltip; the
        // column itself never needs to clip.
        customRender: ({ record }: { record: RunSampleSummary }) => renderScoreCell(record),
      },
      {
        title: '创建时间',
        dataIndex: 'record_start_time',
        key: 'record_start_time',
        width: 140,
        customRender: ({ text }: { text: string | null }) => {
          if (!text) return '—';
          return new Date(text).toLocaleString('zh-CN', {
            month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
          });
        },
      },
      {
        title: '操作',
        key: 'actions',
        width: 90,
        fixed: 'right' as const,
        customRender: ({ record }: { record: RunSampleSummary }) => (
          <Button
            type="link"
            size="small"
            onClick={(e: MouseEvent) => {
              // Stop propagation so the row's own onClick doesn't fire
              // a second time (it would be a no-op since the drawer is
              // already opening, but keeps event handling tidy).
              e.stopPropagation();
              onRowClick(record);
            }}
          >详情</Button>
        ),
      },
    ];

    return () => {
      const counts = data.value?.counts;
      const evOptions = evaluatorOptions.value;
      const evSelected = selectedEvaluator.value;

      const evaluatorSelectOptions = evOptions.map(o => ({
        value: o.evaluatorId,
        label: `${o.name}${o.isCalibrator ? ' · 校准器' : ''}`,
      }));

      const fieldLabelStyle = {
        fontSize: 'var(--text-xs)',
        color: 'var(--color-gray)',
        marginRight: '6px',
        flexShrink: 0,
      } as const;
      const fieldGroupStyle = {
        display: 'inline-flex',
        alignItems: 'center',
        flexWrap: 'wrap' as const,
        gap: '6px',
      };
      const showValueRow = !!evSelected;
      const isNumeric = evSelected?.dataType === 'numeric';
      const isCategoricalLike = !!evSelected && evSelected.labels.length > 0;
      const NUMERIC_OP_OPTIONS = [
        { value: '>=', label: '≥' },
        { value: '>', label: '>' },
        { value: '<=', label: '≤' },
        { value: '<', label: '<' },
        { value: '=', label: '=' },
        { value: '!=', label: '≠' },
      ];

      return (
        <div>
          <div
            style={{
              padding: '14px 18px',
              background: 'var(--color-white)',
              boxShadow: 'var(--shadow-soft)',
              borderRadius: 'var(--radius-lg)',
              marginBottom: '14px',
              display: 'grid',
              rowGap: '12px',
            }}
          >
            {/* Row 1 — exact-match lookups (left) and global toggles (right). */}
            <div
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                alignItems: 'center',
                gap: '10px 18px',
              }}
            >
              <span style={fieldGroupStyle}>
                <span style={fieldLabelStyle}>Sample ID</span>
                <Input
                  v-model:value={sampleIdFilter.value}
                  size="small"
                  allowClear
                  placeholder="精确匹配"
                  style={{ width: '200px' }}
                  onPressEnter={() => { currentPage.value = 1; }}
                />
              </span>
              <span style={fieldGroupStyle}>
                <span style={fieldLabelStyle}>Record ID</span>
                <Input
                  v-model:value={recordIdFilter.value}
                  size="small"
                  allowClear
                  placeholder="精确匹配"
                  style={{ width: '200px' }}
                  onPressEnter={() => { currentPage.value = 1; }}
                />
              </span>
              <span style={{ flex: 1 }} />
              <Button
                size="small"
                type="text"
                icon={<ReloadOutlined />}
                onClick={() => void load()}
                style={{ color: 'var(--color-gray)' }}
              >刷新</Button>
            </div>

            {/* Row 2 — evaluator picker. Compact when no evaluator is
                selected; expands the value-side controls only after a
                pick so the user isn't staring at empty inputs. */}
            {evOptions.length > 0 && (
              <div
                style={{
                  display: 'flex',
                  flexWrap: 'wrap',
                  alignItems: 'center',
                  gap: '10px 14px',
                  paddingTop: '10px',
                  borderTop: '1px dashed var(--color-border)',
                }}
              >
                <span style={fieldGroupStyle}>
                  <span style={fieldLabelStyle}>评估器</span>
                  <Select
                    size="small"
                    v-model:value={evaluatorFilter.value}
                    placeholder="选择评估器或校准器"
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    style={{ width: '240px' }}
                    options={evaluatorSelectOptions}
                  />
                </span>
                {showValueRow && (
                  <span style={fieldGroupStyle}>
                    <StatusChip kind={evSelected!.isCalibrator ? 'warning' : 'info'}>
                      {evSelected!.isCalibrator ? '校准器' : '评估器'}
                    </StatusChip>
                    <StatusChip kind="neutral">
                      {DATA_TYPE_LABEL[evSelected!.dataType] ?? evSelected!.dataType}
                    </StatusChip>
                    <span style={fieldLabelStyle}>评分值</span>
                    {isCategoricalLike && (
                      <Select
                        size="small"
                        v-model:value={labelFilter.value}
                        placeholder="选择"
                        allowClear
                        style={{ width: '160px' }}
                        options={evSelected!.labels.map(l => ({ value: l, label: l }))}
                      />
                    )}
                    {isNumeric && (
                      <>
                        <Select
                          size="small"
                          v-model:value={valueOpFilter.value}
                          placeholder="比较"
                          allowClear
                          style={{ width: '76px' }}
                          options={NUMERIC_OP_OPTIONS}
                        />
                        <InputNumber
                          size="small"
                          v-model:value={valueNumFilter.value}
                          placeholder="阈值"
                          style={{ width: '120px' }}
                          step={0.1}
                          disabled={!valueOpFilter.value}
                        />
                      </>
                    )}
                    {!isCategoricalLike && !isNumeric && (
                      <span style={{ ...fieldLabelStyle, marginRight: 0 }}>
                        （文本类型，不支持按值筛选）
                      </span>
                    )}
                  </span>
                )}
              </div>
            )}
          </div>

          {/* Table */}
          {!data.value && loading.value ? (
            <div style={{ padding: '60px', textAlign: 'center' }}>
              <Spin />
            </div>
          ) : (
            <Table
              class="samples-clickable-table"
              columns={columns}
              dataSource={tableRows.value}
              rowKey="sample_id"
              loading={loading.value}
              scroll={{ x: 'max-content' }}
              pagination={{
                current: currentPage.value,
                pageSize: PAGE_SIZE,
                total: counts?.total ?? 0,
                showSizeChanger: false,
                onChange: (page: number) => { currentPage.value = page; },
              }}
              // ant-design-vue's table prop is ``customRow`` (it's
              // ``onRow`` in React-antd). Using the wrong name silently
              // does nothing — that's why earlier row clicks felt
              // dead.
              customRow={(record: RunSampleSummary) => ({
                onClick: () => onRowClick(record),
                style: { cursor: 'pointer' },
              })}
              locale={{
                emptyText: counts?.total === 0
                  ? '此 Run 尚未产生样本'
                  : '当前过滤条件下无匹配样本',
              }}
            />
          )}
          {/* Reinforce row clickability — Antd's default hover is too
              subtle when the only visual signal that "rows open the
              drawer" is a cursor change. */}
          <style>{`
            .samples-clickable-table .ant-table-tbody > tr:hover > td {
              background: rgba(108, 92, 231, 0.04) !important;
            }
            .samples-clickable-table .ant-table-tbody > tr {
              transition: background 0.12s ease;
            }
          `}</style>

          <SampleDrawer
            open={drawerOpen.value}
            onUpdate:open={(v: boolean) => { drawerOpen.value = v; }}
            samples={samples.value}
            currentIndex={drawerIndex.value}
            onUpdate:currentIndex={(v: number) => { drawerIndex.value = v; }}
            calibratorPairs={calibratorPairs.value}
          />
        </div>
      );
    };
  },
});
