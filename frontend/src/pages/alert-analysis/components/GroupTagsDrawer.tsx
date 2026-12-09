import {
  Drawer,
  Input,
  Select,
  Switch,
  Table,
  message,
} from 'ant-design-vue';
import dayjs from 'dayjs';
import utc from 'dayjs/plugin/utc';
import timezone from 'dayjs/plugin/timezone';
import { computed, defineComponent, ref, watch } from 'vue';

import AlertAnalysisResource from '@/resources/alert-analysis';
import { BUSINESS_LINE_OPTIONS, TAG_MAX_COUNT } from '@/constants/business-lines';

dayjs.extend(utc);
dayjs.extend(timezone);

const SHANGHAI_TZ = 'Asia/Shanghai';

interface GroupRow {
  id: string;
  name: string;
  business_line?: string;
  tags: string[];
  updated_by?: string;
  updated_at?: string;
}

/** 从 axios resp 取 body（兼容 res.data.body / res.body）。 */
function pickBody(res: any): any {
  return res?.data?.body ?? res?.body ?? {};
}

/** 判定接口业务码是否成功（code === 0）。 */
function statusOk(res: any): boolean {
  const code = res?.data?.status?.code ?? res?.status?.code;
  return code === 0 || code === undefined;
}

/** 把后端返回的 UTC 时间（无时区后缀的 naive UTC 串）转上海时区并格式化。 */
function formatTime(dateStr?: string): string {
  if (!dateStr) return '';
  const d = dayjs.utc(dateStr).tz(SHANGHAI_TZ);
  return d.isValid() ? d.format('YYYY-MM-DD HH:mm') : '';
}

export default defineComponent({
  name: 'GroupTagsDrawer',
  props: {
    open: { type: Boolean, default: false },
    defaultSearch: { type: String, default: '' },
    // 可编辑映射 {group_id: true}，由父组件统一拉取下发；仅展示其中可编辑的组
    editableMap: { type: Object as () => Record<string, boolean>, default: () => ({}) },
  },
  emits: ['update:open'],
  setup(props, { emit }) {
    const rows = ref<GroupRow[]>([]);
    const loading = ref(false);
    const search = ref('');
    const lineFilter = ref<string[]>([]);
    const onlyNoLine = ref(false);
    const savingId = ref('');

    const load = async () => {
      loading.value = true;
      try {
        const editable = props.editableMap || {};
        const [groupsRes, tagsRes] = await Promise.all([
          AlertAnalysisResource.listGroups({ hideLoading: true }),
          AlertAnalysisResource.listGroupTags({ hideLoading: true }),
        ]);
        const groups = (pickBody(groupsRes).data || []) as { id: string; name: string }[];
        const tagged = (pickBody(tagsRes).data || []) as GroupRow[];
        const tagMap = new Map<string, GroupRow>();
        tagged.forEach((t) => tagMap.set(String((t as any).id ?? (t as any).group_id), t));
        // 仅展示当前用户有权限编辑的值班组
        rows.value = groups
          .filter((g) => !!editable[String(g.id)])
          .map((g) => {
            const rec = tagMap.get(String(g.id));
            return {
              id: String(g.id),
              name: g.name,
              business_line: (rec as any)?.business_line ?? undefined,
              tags: rec?.tags || [],
              updated_by: rec?.updated_by,
              updated_at: rec?.updated_at,
            };
          });
      } catch {
        message.error('加载值班组业务线 / 标签失败');
      } finally {
        loading.value = false;
      }
    };

    watch(
      () => props.open,
      (v) => {
        if (v) {
          search.value = props.defaultSearch || '';
          load();
        }
      },
    );

    const filteredRows = computed(() => {
      let list = rows.value;
      if (search.value.trim()) {
        const kw = search.value.trim().toLowerCase();
        list = list.filter((r) => (r.name || '').toLowerCase().includes(kw));
      }
      if (lineFilter.value.length) {
        list = list.filter((r) => !!r.business_line && lineFilter.value.includes(r.business_line));
      }
      if (onlyNoLine.value) {
        list = list.filter((r) => !r.business_line);
      }
      return list;
    });

    const saveRow = async (
      row: GroupRow,
      patch: { business_line?: string; tags?: string[] },
    ) => {
      // 防重入：同一行正在保存时忽略后续触发，避免并发 PUT 相互覆盖乐观状态
      if (savingId.value === row.id) return;
      const nextLine = patch.business_line !== undefined ? patch.business_line : row.business_line;
      const nextTags = patch.tags !== undefined ? patch.tags : row.tags;
      if (!nextLine) {
        message.warning('业务线必填，请先选择业务线');
        return;
      }
      const prevLine = row.business_line;
      const prevTags = row.tags;
      row.business_line = nextLine; // 乐观更新
      row.tags = nextTags;
      savingId.value = row.id;
      try {
        const res = await AlertAnalysisResource.putGroupTags({
          groupId: row.id,
          business_line: nextLine,
          tags: nextTags,
        });
        if (!statusOk(res)) {
          row.business_line = prevLine;
          row.tags = prevTags;
          message.error(res?.data?.status?.detail || '保存失败');
          return;
        }
        const body = pickBody(res);
        row.updated_by = body.updated_by;
        row.updated_at = body.updated_at;
        message.success('已保存');
      } catch (e: any) {
        row.business_line = prevLine;
        row.tags = prevTags;
        message.error(e?.data?.status?.detail || '保存失败');
      } finally {
        savingId.value = '';
      }
    };

    const columns = [
      { title: '组名', dataIndex: 'name', key: 'name', width: 180 },
      { title: '业务线', key: 'business_line', width: 180 },
      { title: '标签', key: 'tags' },
      { title: '更新人', dataIndex: 'updated_by', key: 'updated_by', width: 150 },
      { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 160 },
    ];

    const close = () => emit('update:open', false);

    return () => (
      <Drawer
        open={props.open}
        title="值班组业务线 / 标签"
        width={1000}
        onClose={close}
      >
        <div style={{ display: 'flex', gap: '8px', alignItems: 'center', marginBottom: '12px', flexWrap: 'wrap' }}>
          <Input
            v-model:value={search.value}
            placeholder="搜索组名"
            allowClear
            style={{ width: '200px' }}
          />
          <Select
            v-model:value={lineFilter.value}
            mode="multiple"
            placeholder="按业务线过滤"
            allowClear
            options={BUSINESS_LINE_OPTIONS}
            maxTagCount={2}
            style={{ width: '260px' }}
          />
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
            <Switch v-model:checked={onlyNoLine.value} size="small" />
            仅看未填业务线
          </span>
        </div>

        <Table
          rowKey="id"
          size="small"
          loading={loading.value}
          dataSource={filteredRows.value}
          columns={columns as any}
          pagination={{ pageSize: 20, showSizeChanger: true }}
          locale={{ emptyText: '你不在任何值班组中，暂无可编辑的值班组' }}
          v-slots={{
            bodyCell: ({ column, record }: { column: any; record: GroupRow }) => {
              if (column.key === 'business_line') {
                return (
                  <Select
                    value={record.business_line}
                    placeholder="选择业务线"
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    loading={savingId.value === record.id}
                    options={BUSINESS_LINE_OPTIONS}
                    style={{ width: '100%', minWidth: '150px' }}
                    onChange={(val: any) => saveRow(record, { business_line: val as string })}
                  />
                );
              }
              if (column.key === 'tags') {
                return (
                  <Select
                    value={record.tags}
                    mode="tags"
                    placeholder={`输入标签后回车，最多 ${TAG_MAX_COUNT} 个`}
                    allowClear
                    tokenSeparators={[',', '，', ' ']}
                    maxTagCount={TAG_MAX_COUNT}
                    loading={savingId.value === record.id}
                    style={{ width: '100%', minWidth: '240px' }}
                    onChange={(val: any) => {
                      const next = (val as string[]) ?? [];
                      if (next.length > TAG_MAX_COUNT) {
                        message.warning(`标签最多 ${TAG_MAX_COUNT} 个`);
                        saveRow(record, { tags: next.slice(0, TAG_MAX_COUNT) });
                      } else {
                        saveRow(record, { tags: next });
                      }
                    }}
                  />
                );
              }
              if (column.key === 'updated_at') {
                const t = formatTime(record.updated_at);
                if (!t) {
                  return <span style={{ color: 'rgba(0,0,0,0.25)' }}>-</span>;
                }
                return (
                  <span style={{ color: 'rgba(0,0,0,0.65)', fontSize: '13px', fontVariantNumeric: 'tabular-nums' }}>
                    {t}
                  </span>
                );
              }
              if (column.key === 'updated_by') {
                return (
                  <span style={{ color: record.updated_by ? 'rgba(0,0,0,0.65)' : 'rgba(0,0,0,0.25)' }}>
                    {record.updated_by || '-'}
                  </span>
                );
              }
              return undefined;
            },
          }}
        />
      </Drawer>
    );
  },
});
