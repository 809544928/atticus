import { DeleteOutlined, EditOutlined, EyeOutlined } from '@ant-design/icons-vue';
import { message, Modal } from 'ant-design-vue';
import { computed, defineComponent, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import AlertAnalysisResource from '@/resources/alert-analysis';
import TicketResource from '@/resources/ticket';
import { fetchCurrentUser } from '@/utils/user-cache';

import CreateTicketModal from './components/CreateTicketModal';
import TicketDrawer from './components/TicketDrawer';
import { avatarBg, avatarText, clock, prioClass, relTime, shortOwnerName, sourceLabel } from './helpers';
import { TICKET_CSS } from './styles';
import { PRIORITY_LIST, STATUS_META, statusMeta } from './types';
import type { Priority, TicketDetailItem, TicketListItem, TicketStatus } from './types';

const PAGE_SIZE = 20;
const STYLE_ID = 'atk-ticket-style';
const POLL_MS = 8000;

const KPI_DEFS: { key: '' | TicketStatus; label: string; cls: string }[] = [
  { key: '', label: '全部工单', cls: '' },
  { key: 'pending_analysis', label: '分析中', cls: 's-analysis' },
  { key: 'pending_confirm', label: '待确认', cls: 's-confirm' },
  { key: 'pending_verify', label: '验证中', cls: 's-verify' },
  { key: 'closed', label: '已关闭', cls: 's-closed' },
];

const TIME_OPTIONS = [
  { value: '', label: '全部时间' },
  { value: '1d', label: '近 1 天' },
  { value: '7d', label: '近 7 天' },
  { value: '30d', label: '近 30 天' },
];

const STATUS_OPTIONS: { value: '' | TicketStatus; label: string }[] = [
  { value: '', label: '全部状态' },
  { value: 'pending_analysis', label: '分析中' },
  { value: 'pending_confirm', label: '待确认' },
  { value: 'pending_verify', label: '验证中' },
  { value: 'closed', label: '已关闭' },
];

export default defineComponent({
  name: 'TicketPage',
  setup() {
    // ── filter state ──
    const filters = reactive({
      keyword: '',
      kpiStatus: '' as '' | TicketStatus,
      priorities: [] as Priority[],
      sources: [] as string[],
      notifyGroups: [] as string[],
      owners: [] as string[],
      timeRange: '7d',
      sortBy: 'created_at',
      sortDesc: true,
    });

    const list = ref<TicketListItem[]>([]);
    const total = ref(0);
    const counts = ref<Record<string, number>>({});
    const page = ref(1);
    const loading = ref(false);
    const openDropdown = ref('');

    // option pools derived from data
    const sourceOptions = ref<string[]>([]);
    // 负责人：email→name 映射（从工单数据累积），用于下拉选项与激活标签展示
    const ownerNameMap = ref<Record<string, string>>({});
    const ownerOptions = computed(() =>
      Object.entries(ownerNameMap.value).map(([value, label]) => ({ value, label })),
    );
    const ownerLabel = (email?: string | null) => (email ? ownerNameMap.value[email] || email : '');
    // 通知组：id→name 映射 + 下拉选项（来自 alert-admin 告警组），用于把 group_id 展示成名称
    const groupNameMap = ref<Record<string, string>>({});
    const groupFilterOptions = ref<{ value: string; label: string }[]>([]);
    const groupLabel = (id?: string) => (id ? groupNameMap.value[id] || id : '');

    const fetchGroups = async () => {
      try {
        const res = await AlertAnalysisResource.listGroups({ hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        const data: Array<{ id: string; name: string }> = Array.isArray(body.data) ? body.data : [];
        const map: Record<string, string> = {};
        data.forEach((g) => {
          map[String(g.id)] = g.name;
        });
        groupNameMap.value = map;
        groupFilterOptions.value = data.map((g) => ({ value: String(g.id), label: g.name }));
      } catch {
        /* 忽略：拿不到名称时退化为展示 id */
      }
    };

    // drawer / modal
    const drawerOpen = ref(false);
    const detail = ref<TicketDetailItem | null>(null);
    const actionBusy = ref(false);
    const modalOpen = ref(false);
    const modalMode = ref<'create' | 'edit'>('create');
    const modalInitial = ref<TicketDetailItem | null>(null);
    const creating = ref(false);
    const currentUser = ref<{ mail: string; name?: string } | null>(null);

    const openCreate = () => {
      modalMode.value = 'create';
      modalInitial.value = null;
      modalOpen.value = true;
    };
    const openEdit = async (ticketId: string) => {
      try {
        const res = await TicketResource.getTicketDetail({ ticketId, hideLoading: true });
        const body = res?.data?.body as TicketDetailItem | undefined;
        if (!body) {
          message.error('工单不存在或已删除');
          return;
        }
        modalMode.value = 'edit';
        modalInitial.value = body;
        modalOpen.value = true;
      } catch {
        message.error('加载工单详情失败');
      }
    };

    const buildParams = () => ({
      page: page.value,
      pageSize: PAGE_SIZE,
      status: filters.kpiStatus || undefined,
      priorities: filters.priorities.join(',') || undefined,
      sources: filters.sources.join(',') || undefined,
      notifyGroups: filters.notifyGroups.join(',') || undefined,
      owners: filters.owners.join(',') || undefined,
      keyword: filters.keyword.trim() || undefined,
      timeRange: filters.timeRange || undefined,
      sortBy: filters.sortBy,
      sortDesc: filters.sortDesc,
    });

    const fetchList = async (opts: { silent?: boolean } = {}) => {
      if (!opts.silent) loading.value = true;
      try {
        const res = await TicketResource.listTickets({ params: buildParams(), hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        list.value = Array.isArray(body.data) ? body.data : [];
        total.value = body.total ?? 0;
        counts.value = body.counts ?? {};
        // 累积来源选项池（来源无独立字典，从数据累积）
        const srcs = new Set(sourceOptions.value);
        const owners: Record<string, string> = { ...ownerNameMap.value };
        list.value.forEach((t) => {
          if (t.source) srcs.add(t.source);
          if (t.ownerEmail) owners[t.ownerEmail] = t.ownerName || t.ownerEmail;
        });
        sourceOptions.value = Array.from(srcs);
        ownerNameMap.value = owners;
      } catch {
        if (!opts.silent) message.error('加载工单列表失败');
      } finally {
        loading.value = false;
      }
    };

    const reload = () => {
      page.value = 1;
      fetchList();
    };

    // ── KPI ──
    const kpiCount = (key: string) => (key === '' ? counts.value.__all__ ?? 0 : counts.value[key] ?? 0);
    const selectKpi = (key: '' | TicketStatus) => {
      filters.kpiStatus = filters.kpiStatus === key ? '' : key;
      reload();
    };

    // 每个下拉独立的搜索词；关闭时清空。
    const dropdownSearch = reactive<Record<string, string>>({});
    const toggleDropdown = (name: string) => {
      const next = openDropdown.value === name ? '' : name;
      if (openDropdown.value && openDropdown.value !== next) {
        dropdownSearch[openDropdown.value] = '';
      }
      openDropdown.value = next;
    };
    const closeDropdowns = () => {
      if (openDropdown.value) dropdownSearch[openDropdown.value] = '';
      openDropdown.value = '';
    };
    const onDocClick = (e: MouseEvent) => {
      const el = e.target as HTMLElement;
      if (!el.closest('.fsel')) closeDropdowns();
    };

    const toggleMulti = (arr: any[], val: any) => {
      const i = arr.indexOf(val);
      if (i >= 0) arr.splice(i, 1);
      else arr.push(val);
      reload();
    };

    const clearFilters = () => {
      filters.keyword = '';
      filters.priorities = [];
      filters.sources = [];
      filters.notifyGroups = [];
      filters.owners = [];
      filters.kpiStatus = '';
      // 保留 timeRange：清空会变成「全部时间」导致全表查询；要清就点 activeTags 里时间标签的 ✕
      reload();
    };

    const toggleSort = () => {
      filters.sortDesc = !filters.sortDesc;
      reload();
    };
    const sortByUpdated = () => {
      filters.sortBy = filters.sortBy === 'updated_at' ? 'created_at' : 'updated_at';
      reload();
    };

    // ── detail / actions ──
    const fetchDetail = async (ticketId: string, opts: { silent?: boolean } = {}) => {
      try {
        const res = await TicketResource.getTicketDetail({ ticketId, hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? null;
        if (body) detail.value = body;
      } catch {
        if (!opts.silent) message.error('加载工单详情失败');
      }
    };
    // URL 双向同步：?ticketId=xxx 进来自动开抽屉；页内开关抽屉同步回 query，刷新/回退可恢复
    const route = useRoute();
    const router = useRouter();
    const syncQuery = (ticketId: string | null) => {
      const cur = (route.query.ticketId as string | undefined) || '';
      if ((ticketId || '') === cur) return;
      const nextQuery = { ...route.query };
      if (ticketId) nextQuery.ticketId = ticketId;
      else delete nextQuery.ticketId;
      router.replace({ path: route.path, query: nextQuery }).catch(() => undefined);
    };
    const openDetail = async (ticketId: string) => {
      drawerOpen.value = true;
      detail.value = null;
      syncQuery(ticketId);
      await fetchDetail(ticketId);
    };
    const closeDrawer = () => {
      drawerOpen.value = false;
      syncQuery(null);
    };

    const refreshAfterAction = async (body: TicketDetailItem | null) => {
      if (body) detail.value = body;
      else if (detail.value) await openDetail(detail.value.ticketId);
      fetchList({ silent: true });
    };

    const doAction = async (fn: (args: any) => Promise<any>, args: any, okMsg: string) => {
      if (!detail.value) return;
      actionBusy.value = true;
      try {
        const res = await fn({ ticketId: detail.value.ticketId, ...args, hideLoading: true });
        const status = res?.data?.status;
        if (status && status.code !== 0) {
          message.error(status.detail || '操作失败');
        } else {
          message.success(okMsg);
          await refreshAfterAction(res?.data?.body ?? null);
        }
      } catch {
        message.error('操作失败');
      } finally {
        actionBusy.value = false;
      }
    };

    const onConfirm = (p: { note: string; analysisEventId?: string | null }) =>
      doAction(TicketResource.confirm,
        { note: p.note, analysisEventId: p.analysisEventId || undefined },
        '已确认，进入待验证');
    const onReanalyze = (note: string) =>
      doAction(TicketResource.reanalyze, { note }, '已触发重新分析');
    const onFalsePositive = (note: string) =>
      doAction(TicketResource.falsePositive, { note }, '已按误报关闭');
    const onManualVerify = (result: string) =>
      doAction(TicketResource.manualVerify, { result },
        result === 'pass' ? '已判定通过并关闭' : '已退回待确认');
    const onSetEffective = (analysisEventId: string) =>
      doAction(TicketResource.setEffectiveAnalysis, { analysisEventId }, '已设为生效分析版本');

    const onDelete = (t: { ticketId: string; title: string }) => {
      Modal.confirm({
        title: '删除工单',
        content: `确定删除工单「${t.title}」吗？该工单及全部分析/验证/事件记录将一并永久删除，不可恢复。`,
        okText: '删除',
        okType: 'danger',
        cancelText: '取消',
        onOk: async () => {
          try {
            const res = await TicketResource.deleteTicket({ ticketId: t.ticketId, hideLoading: true });
            const status = res?.data?.status;
            if (status && status.code !== 0) {
              message.error(status.detail || '删除失败');
              return;
            }
            message.success('已删除');
            if (detail.value?.ticketId === t.ticketId) {
              drawerOpen.value = false;
              detail.value = null;
            }
            fetchList({ silent: true });
          } catch {
            message.error('删除失败');
          }
        },
      });
    };

    const onModalSubmit = async (payload: any) => {
      creating.value = true;
      try {
        const isEdit = modalMode.value === 'edit' && modalInitial.value;
        const res = isEdit
          ? await TicketResource.updateTicket({
              ticketId: modalInitial.value!.ticketId,
              ...payload,
              hideLoading: true,
            })
          : await TicketResource.createTicket({ ...payload, hideLoading: true });
        const status = res?.data?.status;
        if (status && status.code !== 0) {
          message.error(status.detail || (isEdit ? '保存失败' : '建单失败'));
          return;
        }
        message.success(isEdit ? '已保存' : '工单已创建');
        modalOpen.value = false;
        const editedId = isEdit ? modalInitial.value!.ticketId : null;
        modalInitial.value = null;
        reload();
        // 如果当前抽屉打开的是同一张工单，同步刷新
        if (editedId && detail.value?.ticketId === editedId) {
          fetchDetail(editedId, { silent: true });
        }
      } catch {
        message.error(modalMode.value === 'edit' ? '保存失败' : '建单失败');
      } finally {
        creating.value = false;
      }
    };

    // 同步注入样式（先于首帧）：teleport 抽屉一开始就渲染，等 onMounted 会有裸样式闪现
    if (typeof document !== 'undefined' && !document.getElementById(STYLE_ID)) {
      const style = document.createElement('style');
      style.id = STYLE_ID;
      style.textContent = TICKET_CSS;
      document.head.appendChild(style);
    }

    let timer: any = null;
    onMounted(() => {
      document.addEventListener('click', onDocClick);
      fetchCurrentUser()
        .then((u) => {
          if (u && u.mail) currentUser.value = { mail: u.mail, name: u.name };
        })
        .catch(() => undefined);
      fetchGroups();
      fetchList();
      const initialId = (route.query.ticketId as string | undefined) || '';
      if (initialId) openDetail(initialId).catch(() => undefined);
      timer = setInterval(() => {
        fetchList({ silent: true });
        // 抽屉打开时同步刷新详情；actionBusy 期间跳过避免覆盖用户操作
        if (drawerOpen.value && detail.value && !actionBusy.value) {
          fetchDetail(detail.value.ticketId, { silent: true });
        }
      }, POLL_MS);
    });

    // SPA 内 query 变化（通知链接 / 前进后退）也要响应
    watch(
      () => route.query.ticketId,
      (next, prev) => {
        const id = (next as string | undefined) || '';
        if (id === ((prev as string | undefined) || '')) return;
        if (!id) {
          if (drawerOpen.value) drawerOpen.value = false;
          return;
        }
        if (detail.value?.ticketId !== id) openDetail(id).catch(() => undefined);
      },
    );
    onBeforeUnmount(() => {
      document.removeEventListener('click', onDocClick);
      if (timer) clearInterval(timer);
    });

    const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)));
    const goPage = (p: number) => {
      if (p < 1 || p > totalPages.value) return;
      page.value = p;
      fetchList();
    };

    // ── active filter tags ──
    const activeTags = computed(() => {
      const tags: { key: string; label: string; clear: () => void }[] = [];
      if (filters.priorities.length) {
        tags.push({
          key: 'prio',
          label: `优先级 ${filters.priorities.join(',')}`,
          clear: () => {
            filters.priorities = [];
            reload();
          },
        });
      }
      if (filters.kpiStatus) {
        tags.push({
          key: 'status',
          label: `状态 ${STATUS_OPTIONS.find((o) => o.value === filters.kpiStatus)?.label || filters.kpiStatus}`,
          clear: () => {
            filters.kpiStatus = '';
            reload();
          },
        });
      }
      filters.owners.forEach((email) =>
        tags.push({
          key: `owner-${email}`,
          label: `负责人 ${ownerLabel(email)}`,
          clear: () => toggleMulti(filters.owners, email),
        }),
      );
      filters.sources.forEach((s) =>
        tags.push({ key: `src-${s}`, label: `来源 ${sourceLabel(s)}`, clear: () => toggleMulti(filters.sources, s) }),
      );
      filters.notifyGroups.forEach((g) =>
        tags.push({
          key: `grp-${g}`,
          label: `通知组 ${groupLabel(g)}`,
          clear: () => toggleMulti(filters.notifyGroups, g),
        }),
      );
      if (filters.timeRange) {
        tags.push({
          key: 'time',
          label: `时间 ${TIME_OPTIONS.find((o) => o.value === filters.timeRange)?.label || filters.timeRange}`,
          clear: () => {
            filters.timeRange = '';
            reload();
          },
        });
      }
      if (filters.keyword.trim()) {
        tags.push({
          key: 'kw',
          label: `搜索 "${filters.keyword.trim()}"`,
          clear: () => {
            filters.keyword = '';
            reload();
          },
        });
      }
      return tags;
    });

    // ── renderers ──
    const renderDropdown = (
      name: string,
      cap: string,
      summary: string,
      options: { value: string; label: string }[],
      selected: string[],
      onPick: (v: string) => void,
      single = false,
      searchable = false,
    ) => {
      const has = selected.length > 0;
      const kw = (dropdownSearch[name] || '').trim().toLowerCase();
      // 模糊匹配 label/value，命中即保留；空搜索词时全量
      const filtered = !searchable || !kw
        ? options
        : options.filter(
            (o) =>
              o.label.toLowerCase().includes(kw) || o.value.toLowerCase().includes(kw),
          );
      return (
        <div class="fsel">
          <button class={has ? 'has' : ''} onClick={() => toggleDropdown(name)}>
            <span class="cap">{cap}</span> {summary} <span class="arr">▾</span>
          </button>
          {openDropdown.value === name ? (
            <div class="fpop" style={searchable ? { minWidth: '220px' } : undefined}>
              {searchable ? (
                <div
                  style={{
                    position: 'sticky',
                    top: '-6px',
                    background: '#fff',
                    padding: '4px 4px 6px',
                    margin: '-6px -6px 4px',
                    borderBottom: '1px solid var(--color-gray-light)',
                    zIndex: 1,
                  }}
                >
                  <input
                    type="text"
                    placeholder="搜索…"
                    value={dropdownSearch[name] || ''}
                    style={{
                      width: '100%',
                      padding: '6px 10px',
                      border: '1px solid var(--color-gray-light)',
                      borderRadius: '6px',
                      fontSize: '12px',
                      fontFamily: 'inherit',
                      outline: 'none',
                      color: '#3a3a3c',
                      background: 'var(--color-off-white)',
                      boxSizing: 'border-box',
                    }}
                    onInput={(e: Event) => {
                      dropdownSearch[name] = (e.target as HTMLInputElement).value;
                    }}
                    onClick={(e: Event) => e.stopPropagation()}
                  />
                </div>
              ) : null}
              {filtered.length ? (
                filtered.map((o) => {
                  const on = single ? selected[0] === o.value : selected.includes(o.value);
                  return (
                    <div class={`opt${on ? ' on' : ''}`} onClick={() => onPick(o.value)}>
                      {!single ? <span>{on ? '☑' : '☐'}</span> : null}
                      {o.label}
                    </div>
                  );
                })
              ) : (
                <div style={{ padding: '14px 10px', fontSize: '12px', color: 'var(--color-gray)', textAlign: 'center' }}>
                  无匹配项
                </div>
              )}
            </div>
          ) : null}
        </div>
      );
    };

    const renderRow = (t: TicketListItem) => {
      const sMeta = statusMeta(t);
      const showVerify = t.status === 'pending_verify' && t.verifyState;
      return (
        <div class={`trow ${sMeta.cls}`} onClick={() => openDetail(t.ticketId)}>
          <div>
            <span class={prioClass(t.priority)}>{t.priority}</span>
          </div>
          <div class="tmain">
            <div class="tt">{t.title}</div>
            <div class="sub">
              <span class="id" title={t.ticketId}>{t.ticketId}</span>
              <span class="src">{sourceLabel(t.source)}</span>
              {(t.labels || []).map((l) => (
                <span class={`tag-mini${l === '误报' || l === '已回写' ? ' ok' : ''}`}>{l}</span>
              ))}
            </div>
          </div>
          <div>
            <span class="stag">
              <span class="d" />
              {sMeta.label}
            </span>
            {showVerify ? (
              <div class="vmini">
                {Array.from({ length: t.verifyState!.consecutiveRequired }, (_, i) => (
                  <i class={i < t.verifyState!.consecutivePass ? 'pass' : ''} />
                ))}
              </div>
            ) : null}
          </div>
          <div>
            <div class={`owner${t.ownerIsMe ? ' me' : ''}`}>
              <span class="av" style={{ background: avatarBg(t.ownerName, t.ownerIsMe) }}>
                {avatarText(t.ownerName, t.ownerIsMe)}
              </span>
              {t.ownerName ? (
                <div title={t.ownerEmail || t.ownerName || ''}>
                  {shortOwnerName(t.ownerName)}
                  {t.ownerIsMe ? <span class="me-tag"> · 我</span> : null}
                </div>
              ) : (
                <div style={{ color: 'var(--color-gray)' }}>待分配</div>
              )}
            </div>
          </div>
          <div style={{ minWidth: 0 }}>{t.notifyGroup ? <span class="grp" title={groupLabel(t.notifyGroup)}>{groupLabel(t.notifyGroup)}</span> : <span style={{ color: 'var(--color-gray)' }}>—</span>}</div>
          <div class="tm">
            {relTime(t.updatedAt)}
            <small>{clock(t.updatedAt)}</small>
          </div>
          <div class="rowact" onClick={(e: MouseEvent) => e.stopPropagation()}>
            <button class="iconbtn" title="详情" onClick={() => openDetail(t.ticketId)}>
              <EyeOutlined />
            </button>
            <button class="iconbtn" title="编辑工单" onClick={() => openEdit(t.ticketId)}>
              <EditOutlined />
            </button>
            {t.isMine ? (() => {
              const busyTask = t.status === 'pending_analysis' || t.status === 'pending_verify';
              return (
                <button
                  class="iconbtn del"
                  disabled={busyTask}
                  title={busyTask ? '工单正在分析/验证中，请等待任务完成或先关闭后再删除' : '删除工单（不可恢复）'}
                  onClick={() => onDelete({ ticketId: t.ticketId, title: t.title })}
                >
                  <DeleteOutlined />
                </button>
              );
            })() : null}
          </div>
        </div>
      );
    };

    return () => (
      <div class="atk-ticket">
        <div class="main">
          {/* 顶部标题 + KPI */}
          <div class="topbar">
            <div class="kpis" style={{ marginTop: 0 }}>
              {KPI_DEFS.map((k) => (
                <div
                  class={`kpi ${k.cls}${filters.kpiStatus === k.key ? ' sel' : ''}`}
                  onClick={() => selectKpi(k.key)}
                >
                  <div class="n">{kpiCount(k.key)}</div>
                  <div class="l">
                    <span class="dot" style={k.key === '' ? { background: 'var(--color-primary)' } : {}} />
                    {k.label}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* 强化筛选栏（order:-1 → 排到 KPI 卡片上方，KPI 与列表保持源码顺序） */}
          <div class="filters" style={{ order: -1 }}>
            <div class="frow">
              <div class="search">
                <span>🔍</span>
                <input
                  placeholder="搜索标题 / 工单ID"
                  value={filters.keyword}
                  onInput={(e: Event) => (filters.keyword = (e.target as HTMLInputElement).value)}
                  onKeydown={(e: KeyboardEvent) => {
                    if (e.key === 'Enter') reload();
                  }}
                />
                <span class="scope">标题+ID</span>
              </div>
              {renderDropdown(
                'status',
                '状态',
                STATUS_OPTIONS.find((o) => o.value === filters.kpiStatus)?.label || '全部状态',
                STATUS_OPTIONS.map((o) => ({ value: o.value, label: o.label })),
                filters.kpiStatus ? [filters.kpiStatus] : [],
                (v) => {
                  filters.kpiStatus = v as '' | TicketStatus;
                  closeDropdowns();
                  reload();
                },
                true,
              )}
              {renderDropdown(
                'priority',
                '优先级',
                filters.priorities.length ? filters.priorities.join('·') : '全部',
                PRIORITY_LIST.map((p) => ({ value: p, label: p })),
                filters.priorities,
                (v) => toggleMulti(filters.priorities, v as Priority),
              )}
              {renderDropdown(
                'owner',
                '负责人',
                filters.owners.length ? `${filters.owners.length} 人` : '全部',
                ownerOptions.value,
                filters.owners,
                (v) => toggleMulti(filters.owners, v),
                false,
                true,
              )}
              {renderDropdown(
                'source',
                '来源',
                filters.sources.length ? `${filters.sources.length} 项` : '全部来源',
                sourceOptions.value.map((s) => ({ value: s, label: sourceLabel(s) })),
                filters.sources,
                (v) => toggleMulti(filters.sources, v),
                false,
                true,
              )}
              {renderDropdown(
                'group',
                '通知组',
                filters.notifyGroups.length ? `${filters.notifyGroups.length} 项` : '全部',
                groupFilterOptions.value,
                filters.notifyGroups,
                (v) => toggleMulti(filters.notifyGroups, v),
                false,
                true,
              )}
              {renderDropdown(
                'time',
                '时间',
                TIME_OPTIONS.find((o) => o.value === filters.timeRange)?.label || '全部时间',
                TIME_OPTIONS,
                filters.timeRange ? [filters.timeRange] : [],
                (v) => {
                  filters.timeRange = v;
                  closeDropdowns();
                  reload();
                },
                true,
              )}
              <button class="btn btn-primary" style={{ marginLeft: 'auto' }} onClick={openCreate}>
                ＋ 新建工单
              </button>
            </div>
            <div class="frow">
              <div class="fmeta">
                <div class="activef">
                  {activeTags.value.map((tag) => (
                    <span class="tag">
                      {tag.label}
                      <span class="x" onClick={tag.clear}>
                        ✕
                      </span>
                    </span>
                  ))}
                </div>
                <span class="clearf" onClick={clearFilters}>
                  清空筛选
                </span>
                <div class="fdivider" />
                <div class="sortby" onClick={toggleSort}>
                  排序{' '}
                  <b>
                    {filters.sortBy === 'updated_at' ? '最近更新' : '最新创建'} {filters.sortDesc ? '▾' : '▴'}
                  </b>
                </div>
              </div>
            </div>
          </div>

          {/* 列表 */}
          <div class="listwrap">
            <div class="thead">
              <div>优先级</div>
              <div>工单</div>
              <div>状态</div>
              <div>负责人</div>
              <div>通知组</div>
              <div class="sortable" onClick={sortByUpdated}>
                更新时间 {filters.sortBy === 'updated_at' ? (filters.sortDesc ? '▾' : '▴') : ''}
              </div>
              <div style={{ textAlign: 'right' }}>操作</div>
            </div>

            {list.value.length ? (
              list.value.map((t) => renderRow(t))
            ) : (
              <div class="empty">{loading.value ? '加载中…' : '没有匹配的工单'}</div>
            )}

            {total.value > 0 ? (
              <div class="pager">
                <div class="info">
                  显示 {(page.value - 1) * PAGE_SIZE + 1}–{Math.min(page.value * PAGE_SIZE, total.value)} 条，共{' '}
                  <b>{total.value}</b> 条匹配
                </div>
                <div class="pages">
                  <button disabled={page.value <= 1} onClick={() => goPage(page.value - 1)}>
                    ‹
                  </button>
                  {Array.from({ length: Math.min(totalPages.value, 6) }, (_, i) => i + 1).map((p) => (
                    <button class={p === page.value ? 'on' : ''} onClick={() => goPage(p)}>
                      {p}
                    </button>
                  ))}
                  <button disabled={page.value >= totalPages.value} onClick={() => goPage(page.value + 1)}>
                    ›
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        </div>

        <TicketDrawer
          open={drawerOpen.value}
          ticket={detail.value}
          groupNameMap={groupNameMap.value}
          busy={actionBusy.value}
          currentUserMail={currentUser.value?.mail || ''}
          onClose={closeDrawer}
          onConfirm={onConfirm}
          onReanalyze={onReanalyze}
          onFalsePositive={onFalsePositive}
          onManualVerify={onManualVerify}
          onSetEffective={onSetEffective}
        />

        <CreateTicketModal
          open={modalOpen.value}
          submitting={creating.value}
          mode={modalMode.value}
          initialTicket={modalInitial.value}
          currentUser={currentUser.value}
          onClose={() => (modalOpen.value = false)}
          onSubmit={onModalSubmit}
        />
      </div>
    );
  },
});
