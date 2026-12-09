import {
  BellOutlined,
  StopOutlined,
  SwapOutlined,
} from '@ant-design/icons-vue';
import {
  AutoComplete,
  Button,
  Dropdown,
  Empty,
  Menu,
  Modal,
  Select,
  Spin,
  Table,
  Tag,
  message,
} from 'ant-design-vue';
import {
  computed,
  defineComponent,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from 'vue';
import { useRoute } from 'vue-router';

import LifesaverResource from '@/resources/lifesaver';
import {
  buildEmployeeMailSelectOptions,
  employeeNameByMail,
  employeeOptionSearchText,
  fetchEmployeesCached,
  filterEmployeeSelectOption,
  normalizeEmployeeOption,
  type EmployeeOption,
} from '@/utils/employee-cache';

import ReviewDrawer, { type SampleRef } from './components/ReviewDrawer';
import {
  formatDateTimeMinute,
  loadPersistedValue,
  savePersistedValue,
} from './constants';

interface ExperimentOption {
  experiment_id: string;
  experiment_name: string;
  is_admin: boolean;
}

interface SampleSummary {
  run_id: string;
  sample_id: string;
  assignee: string | null;
  task_ids: string[];
  task_count: number;
  completed_count: number;
  expired_count: number;
  skipped_count: number;
  cancelled_count: number;
  due_at: string | null;
  created_at: string | null;
  all_done: boolean;
  status: string;
  is_mine: boolean;
}

interface Stats {
  total: number;
  open: number;
  assigned: number;
  completed: number;
  expired: number;
  skipped: number;
  cancelled: number;
}

interface AssigneeStat {
  assignee: string;
  pending_count: number;
  total_count: number;
}

const PAGE_SIZE = 20;
const EXPERIMENT_PAGE_SIZE = 50;

const SELECTED_EXP_STORAGE = 'eval:reviews:experiment-id';
/** Persist the chosen run per-experiment so switching back restores it. */
const runStorageKey = (expId: string) => `eval:reviews:run-id:${expId}`;

/** Returns ``true`` if the response carries a non-zero business status code. */
function apiFailed(res: any, fallback: string): string | null {
  const st = res?.data?.status;
  if (!st) return null;
  if (st.code === 0) return null;
  return st.detail || fallback;
}

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'assigned', label: '待审' },
  { value: 'completed', label: '已完成' },
  { value: 'cancelled', label: '已取消' },
];

export default defineComponent({
  name: 'ReviewsPage',
  setup() {
    const route = useRoute();
    const loading = ref(false);
    const experimentsLoading = ref(false);
    const experimentSearchLoading = ref(false);
    const experiments = ref<ExperimentOption[]>([]);
    const experimentSearchResults = ref<ExperimentOption[] | null>(null);
    const experimentOptionCache = ref<Record<string, ExperimentOption>>({});
    const experimentSearch = ref('');
    const experimentTotal = ref(0);
    const defaultExperimentTotal = ref(0);
    const initialExperimentLoaded = ref(false);
    const selectedExpId = ref('');
    const isAdminForSelected = ref(false);

    const items = ref<SampleSummary[]>([]);
    const total = ref(0);
    const currentPage = ref(1);
    const assigneeStats = ref<AssigneeStat[]>([]);
    const filterStatus = ref('assigned');
    const filterAssignee = ref<string | undefined>(undefined);
    const filterRunId = ref<string | undefined>(undefined);
    const runOptions = ref<{ run_id: string; created_at: string | null }[]>([]);

    const stats = ref<Stats>({
      total: 0,
      open: 0,
      assigned: 0,
      completed: 0,
      expired: 0,
      skipped: 0,
      cancelled: 0,
    });
    const statsLoading = ref(false);

    // Drawer
    const drawerOpen = ref(false);
    const drawerIndex = ref(0);
    const drawerSamples = ref<SampleRef[]>([]);

    // Reassign (single + batch)
    const reassignVisible = ref(false);
    const reassignTarget = ref<SampleSummary | null>(null);
    const reassignTo = ref('');
    const reassigning = ref(false);
    const employeeOptions = ref<EmployeeOption[]>([]);
    const selectedRowKeys = ref<string[]>([]);
    const batchReassignVisible = ref(false);
    const batchReassignTo = ref('');

    const displayedExperiments = computed(
      () => experimentSearchResults.value ?? experiments.value,
    );

    const rememberExperimentOptions = (items: ExperimentOption[]) => {
      experimentOptionCache.value = {
        ...experimentOptionCache.value,
        ...Object.fromEntries(items.map((item) => [item.experiment_id, item])),
      };
    };

    const selectedExperimentOption = computed(() =>
      selectedExpId.value
        ? experimentOptionCache.value[selectedExpId.value]
        : undefined,
    );

    const experimentSelectOptions = computed(() => {
      const rows = [...displayedExperiments.value];
      const selected = selectedExperimentOption.value;
      if (
        selected &&
        !rows.some((e) => e.experiment_id === selected.experiment_id)
      ) {
        rows.unshift(selected);
      }
      return rows.map((e) => ({
        value: e.experiment_id,
        label: e.experiment_name,
        is_admin: e.is_admin,
      }));
    });

    const assigneeFilterOptions = computed(() => {
      // Source from the experiment-wide stats so the dropdown isn't limited
      // to assignees visible on the current page.
      return assigneeStats.value.map((s) => {
        const emp = employeeOptions.value
          .map((row) => normalizeEmployeeOption(row))
          .find((e) => e.mail === s.assignee);
        const name = employeeNameByMail(employeeOptions.value, s.assignee);
        return {
          value: s.assignee,
          label: name !== s.assignee ? `${name} · ${s.assignee}` : s.assignee,
          searchText: emp ? employeeOptionSearchText(emp) : undefined,
        };
      });
    });

    const resolveAssigneeFilter = (
      raw: string | undefined,
    ): string | undefined => {
      if (!raw?.trim()) return undefined;
      const t = raw.trim();
      const opts = assigneeFilterOptions.value;
      if (opts.some((o) => o.value === t)) return t;
      const kw = t.toLowerCase();
      const matches = opts.filter((o) => filterEmployeeSelectOption(kw, o));
      if (matches.length === 1) return matches[0].value as string;
      return t;
    };

    let assigneeFilterTimer: ReturnType<typeof setTimeout> | undefined;

    const findExperimentById = async (
      experimentId: string | undefined,
    ): Promise<ExperimentOption | undefined> => {
      if (!experimentId) return undefined;
      const cached = experimentOptionCache.value[experimentId];
      if (cached) return cached;
      const local = experiments.value.find(
        (e) => e.experiment_id === experimentId,
      );
      if (local) return local;

      try {
        const res = await LifesaverResource.listReviewExperiments({
          params: {
            limit: EXPERIMENT_PAGE_SIZE,
            offset: 0,
            keyword: experimentId,
          },
        });
        const items = res?.data?.body?.items ?? [];
        rememberExperimentOptions(items);
        return items.find(
          (e: ExperimentOption) => e.experiment_id === experimentId,
        );
      } catch {
        return undefined;
      }
    };

    const fetchExperiments = async () => {
      experimentsLoading.value = true;
      try {
        const params: Record<string, any> = {
          limit: EXPERIMENT_PAGE_SIZE,
          offset: 0,
        };
        const res = await LifesaverResource.listReviewExperiments({ params });
        const body = res?.data?.body ?? {};
        experiments.value = body.items ?? [];
        rememberExperimentOptions(experiments.value);
        experimentTotal.value = body.total ?? 0;
        defaultExperimentTotal.value = experimentTotal.value;
        experimentSearchResults.value = null;
        // Only auto-select on the very first successful load — subsequent
        // searches must not yank the user away from the current selection.
        if (
          !initialExperimentLoaded.value &&
          experiments.value.length > 0 &&
          !selectedExpId.value
        ) {
          // Priority: URL query (deep-link) > persisted choice > first item.
          const urlExpId = route.query.experimentId as string | undefined;
          const persistedExpId =
            loadPersistedValue(SELECTED_EXP_STORAGE) ?? undefined;
          const pick = (id?: string) =>
            id
              ? experiments.value.find((e) => e.experiment_id === id)
              : undefined;
          const match =
            (await findExperimentById(urlExpId)) ?? pick(persistedExpId);
          selectedExpId.value = match
            ? match.experiment_id
            : experiments.value[0].experiment_id;
        }
        initialExperimentLoaded.value = true;
      } catch {
        experiments.value = [];
        experimentTotal.value = 0;
      } finally {
        experimentsLoading.value = false;
      }
    };

    let experimentSearchTimer: ReturnType<typeof setTimeout> | undefined;
    let experimentSearchSeq = 0;
    const fetchExperimentSearchResults = async (keyword: string) => {
      const kw = keyword.trim();
      const seq = ++experimentSearchSeq;
      if (!kw) {
        experimentSearchResults.value = null;
        experimentTotal.value = defaultExperimentTotal.value;
        return;
      }
      experimentSearchLoading.value = true;
      try {
        const res = await LifesaverResource.listReviewExperiments({
          params: {
            limit: EXPERIMENT_PAGE_SIZE,
            offset: 0,
            keyword: kw,
          },
        });
        if (seq !== experimentSearchSeq) return;
        const body = res?.data?.body ?? {};
        experimentSearchResults.value = body.items ?? [];
        rememberExperimentOptions(experimentSearchResults.value);
        experimentTotal.value = body.total ?? 0;
      } catch {
        if (seq !== experimentSearchSeq) return;
        experimentSearchResults.value = [];
        experimentTotal.value = 0;
      } finally {
        if (seq === experimentSearchSeq) {
          experimentSearchLoading.value = false;
        }
      }
    };

    const handleExperimentSearch = (value: string) => {
      experimentSearch.value = value;
      clearTimeout(experimentSearchTimer);
      experimentSearchTimer = setTimeout(() => {
        fetchExperimentSearchResults(value);
      }, 300);
    };

    const fetchAssigneeStats = async () => {
      if (!selectedExpId.value) {
        assigneeStats.value = [];
        return;
      }
      try {
        const params: Record<string, any> = {
          experimentId: selectedExpId.value,
        };
        if (filterRunId.value) params.run_id = filterRunId.value;
        const res = await LifesaverResource.listExperimentAssigneeStats({
          params,
        });
        const body = res?.data?.body ?? {};
        assigneeStats.value = body.items ?? [];
      } catch {
        assigneeStats.value = [];
      }
    };

    const fetchRuns = async () => {
      if (!selectedExpId.value) {
        runOptions.value = [];
        return;
      }
      try {
        const res = await LifesaverResource.listExperimentReviewRuns({
          experimentId: selectedExpId.value,
        });
        const items = res?.data?.body?.items ?? [];
        runOptions.value = items;
        if (items.length > 0) {
          // Restore the persisted run for this experiment when it's still
          // a valid option; otherwise default to the latest run.
          const persistedRunId = loadPersistedValue(
            runStorageKey(selectedExpId.value),
          );
          const stillValid =
            persistedRunId &&
            items.some((r: { run_id: string }) => r.run_id === persistedRunId);
          if (persistedRunId && !stillValid) {
            // Stored run was deleted — clear the stale key so it can't linger.
            savePersistedValue(runStorageKey(selectedExpId.value), null);
          }
          filterRunId.value = stillValid ? persistedRunId! : items[0].run_id;
        } else {
          filterRunId.value = undefined;
        }
      } catch {
        runOptions.value = [];
        filterRunId.value = undefined;
      }
    };

    const fetchStats = async () => {
      if (!selectedExpId.value) return;
      statsLoading.value = true;
      try {
        const p: Record<string, any> = { experimentId: selectedExpId.value };
        if (filterRunId.value) p.run_id = filterRunId.value;
        const res = await LifesaverResource.getExperimentStats({ params: p });
        stats.value = res?.data?.body ?? stats.value;
      } catch {
        /* ignore */
      } finally {
        statsLoading.value = false;
      }
    };

    const fetchList = async (page = currentPage.value) => {
      if (!selectedExpId.value) return;
      // No runs yet → backend requires run_id, so skip the request and
      // render an empty list instead of surfacing a validation error.
      if (!filterRunId.value) {
        items.value = [];
        total.value = 0;
        currentPage.value = 1;
        drawerSamples.value = [];
        return;
      }
      loading.value = true;
      try {
        const params: Record<string, any> = {
          limit: PAGE_SIZE,
          offset: (page - 1) * PAGE_SIZE,
        };
        if (filterStatus.value) params.status = filterStatus.value;
        const assigneeParam = resolveAssigneeFilter(filterAssignee.value);
        if (assigneeParam) params.assignee = assigneeParam;
        if (filterRunId.value) params.run_id = filterRunId.value;

        const res = await LifesaverResource.listExperimentSamples({
          params: { experimentId: selectedExpId.value, ...params },
        });
        const body = res?.data?.body ?? {};
        items.value = body.items ?? [];
        total.value = body.total ?? 0;
        currentPage.value = page;

        const prevSampleId = drawerOpen.value
          ? drawerSamples.value[drawerIndex.value]?.sample_id
          : undefined;
        drawerSamples.value = items.value.map((it) => ({
          run_id: it.run_id,
          sample_id: it.sample_id,
          assignee: it.assignee ?? undefined,
          task_ids: it.task_ids ?? [],
        }));
        if (drawerOpen.value && prevSampleId) {
          const nextIdx = drawerSamples.value.findIndex(
            (s) => s.sample_id === prevSampleId,
          );
          if (nextIdx >= 0) {
            drawerIndex.value = nextIdx;
          } else if (drawerSamples.value.length === 0) {
            // 列表已空（最后一个 sample 提交完成）：关闭抽屉，重置游标。
            drawerOpen.value = false;
            drawerIndex.value = 0;
          } else {
            // 上一条 sample 已不在列表中，但还有后续待审：
            // 把游标钳制在有效范围内，由 watch 触发新 sample 的详情拉取。
            drawerIndex.value = Math.min(
              drawerIndex.value,
              drawerSamples.value.length - 1,
            );
          }
        }
      } catch {
        items.value = [];
        total.value = 0;
      } finally {
        loading.value = false;
      }
    };

    // Hide the global "评测中心 / 审核" breadcrumb while this page is
    // active. Apply synchronously in setup() so the class is in place
    // before the first paint — using onMounted causes a brief flash since
    // the breadcrumb renders during the same tick. The page already has
    // its own "审核" header and doesn't need the global trail.
    const HIDE_BREADCRUMB_CLASS = 'lifesaver-hide-breadcrumb';
    const HIDE_BREADCRUMB_STYLE_ID = 'lifesaver-hide-breadcrumb-style';
    if (typeof document !== 'undefined') {
      // Inject the rule into <head> on the synchronous setup path so it's
      // present before the first frame — this avoids the brief flash that
      // happens when the rule lives in a <style> rendered as part of the
      // page template (which only attaches after Vue paints the route).
      if (!document.getElementById(HIDE_BREADCRUMB_STYLE_ID)) {
        const styleEl = document.createElement('style');
        styleEl.id = HIDE_BREADCRUMB_STYLE_ID;
        styleEl.textContent = `body.${HIDE_BREADCRUMB_CLASS} .max-breadcrumb { display: none !important; }`;
        document.head.appendChild(styleEl);
      }
      document.body.classList.add(HIDE_BREADCRUMB_CLASS);
    }
    onMounted(async () => {
      fetchEmployeesCached().then((opts) => {
        employeeOptions.value = opts;
      });
      await fetchExperiments();
    });
    onBeforeUnmount(() => {
      if (typeof document !== 'undefined') {
        document.body.classList.remove(HIDE_BREADCRUMB_CLASS);
      }
    });

    /** True while ``selectedExpId`` is being swapped; suppresses the
     * ``[filterStatus, filterRunId]`` watcher so it doesn't fire mid-swap
     * with a stale run_id and trigger spurious "run does not belong to
     * this experiment" toasts. */
    const switchingExperiment = ref(false);

    watch(selectedExpId, async () => {
      const exp = selectedExperimentOption.value;
      isAdminForSelected.value = exp?.is_admin ?? false;
      experimentSearch.value = '';
      experimentSearchResults.value = null;
      experimentTotal.value = defaultExperimentTotal.value;
      clearTimeout(experimentSearchTimer);
      switchingExperiment.value = true;
      currentPage.value = 1;
      // Clear stale state from the previous experiment.
      filterRunId.value = undefined;
      filterStatus.value = 'assigned';
      filterAssignee.value = undefined;
      selectedRowKeys.value = [];
      // ``fetchRuns`` may set ``filterRunId`` to the new experiment's
      // first run, or leave it ``undefined`` (no runs).
      await fetchRuns();
      switchingExperiment.value = false;
      // Now run the dependent fetches once with consistent state.
      fetchStats();
      fetchAssigneeStats();
      fetchList(1);
    });

    // Persist the experiment / run selections so navigating away and
    // back restores the user's choice instead of resetting to defaults.
    watch(selectedExpId, (v) => savePersistedValue(SELECTED_EXP_STORAGE, v));
    watch(
      () => route.query.experimentId,
      async (value) => {
        const expId = value as string | undefined;
        if (!expId || expId === selectedExpId.value) return;
        const match = await findExperimentById(expId);
        if (match) selectedExpId.value = match.experiment_id;
      },
    );
    watch(filterRunId, (v) => {
      // Only persist a concrete run; the transient ``undefined`` set while
      // switching experiments must not wipe the stored choice.
      if (v && selectedExpId.value) {
        savePersistedValue(runStorageKey(selectedExpId.value), v);
      }
    });

    watch([filterStatus, filterRunId], () => {
      // Guard: while ``selectedExpId`` is being swapped, the experiment
      // change watcher is responsible for refetching once the new
      // run_id is in place. Skip here to avoid an in-between state
      // that pairs the new experimentId with the old run_id.
      if (switchingExperiment.value) return;
      currentPage.value = 1;
      fetchStats();
      fetchAssigneeStats();
      fetchList(1);
    });

    watch(filterAssignee, () => {
      clearTimeout(assigneeFilterTimer);
      assigneeFilterTimer = setTimeout(() => {
        currentPage.value = 1;
        fetchStats();
        fetchList(1);
      }, 300);
    });

    const openDrawer = (index: number) => {
      drawerIndex.value = index;
      drawerOpen.value = true;
    };

    const onSubmitted = () => {
      fetchList(currentPage.value);
      fetchStats();
      fetchAssigneeStats();
    };

    /** Drawer asks the parent to advance past the current page when the
     * user clicks 「提交并下一个」on the last sample of the current page.
     *
     * Without this hop, the drawer would either:
     *   - sit on the freshly-submitted (now-completed) sample, OR
     *   - get clamped to ``length-1`` (showing the previous, already-
     *     submitted sample) once ``fetchList`` repopulated the same
     *     page with one fewer assigned row.
     *
     * Strategy: refetch the SAME page first so we know the up-to-date
     * total. If items remain on this page, jump the cursor to row 0
     * (the first un-graded sample). If the page is now empty, try
     * the next page; if no next page exists, close the drawer.
     */
    const onRequestNextPage = async () => {
      // ``fetchList`` will close the drawer if the page comes back
      // empty — but we want to make our own decision here (next page
      // / really done). Pin it open across the refetch and re-evaluate.
      const wasOpen = drawerOpen.value;

      // Fire stats refresh in parallel with the page refetch.
      fetchStats();
      fetchAssigneeStats();
      await fetchList(currentPage.value);
      if (wasOpen) drawerOpen.value = true;

      const totalPages = Math.max(1, Math.ceil((total.value || 0) / PAGE_SIZE));

      // Items remaining on the current page after submission?
      if (drawerSamples.value.length > 0) {
        // ``fetchList`` may have clamped drawerIndex; reset to row 0
        // so the drawer always shows the first un-graded sample on
        // this page rather than backtracking to one the user passed.
        drawerIndex.value = 0;
        message.success('已提交，跳转下一条');
        return;
      }

      // Current page emptied. Try the next page if it exists.
      if (currentPage.value < totalPages) {
        await fetchList(currentPage.value + 1);
        if (wasOpen) drawerOpen.value = true;
        if (drawerSamples.value.length > 0) {
          drawerIndex.value = 0;
          message.success('已提交，跳转下一页');
          return;
        }
      }

      // Nothing left to grade — close the drawer and let the user
      // see the empty state.
      drawerOpen.value = false;
      drawerIndex.value = 0;
      message.success('已提交，所有待审任务已完成');
    };

    const handleReassign = (record: SampleSummary, e: Event) => {
      e.stopPropagation();
      reassignTarget.value = record;
      reassignTo.value = '';
      reassignVisible.value = true;
    };

    const doReassign = async () => {
      if (!reassignTarget.value || !reassignTo.value) return;
      reassigning.value = true;
      try {
        const res = await LifesaverResource.reassignSample({
          runId: reassignTarget.value.run_id,
          sampleId: reassignTarget.value.sample_id,
          new_assignee: reassignTo.value,
          task_ids: reassignTarget.value.task_ids ?? [],
          old_assignee: reassignTarget.value.assignee,
        });
        const err = apiFailed(res, '重新分配失败');
        if (err) {
          message.error(err);
          return;
        }
        message.success('已重新分配');
        reassignVisible.value = false;
        fetchList(currentPage.value);
        fetchStats();
        fetchAssigneeStats();
      } catch {
        message.error('重新分配失败');
      } finally {
        reassigning.value = false;
      }
    };

    const doBatchReassign = async () => {
      if (!batchReassignTo.value || selectedRowKeys.value.length === 0) return;
      reassigning.value = true;
      try {
        const keySet = new Set(selectedRowKeys.value);
        const selected = items.value.filter((r) =>
          keySet.has(
            `${r.run_id}_${r.sample_id}_${
              r.assignee ?? r.task_ids?.[0] ?? 'unassigned'
            }`,
          ),
        );
        const allTaskIds = selected.flatMap((r) => r.task_ids ?? []);
        const res = await LifesaverResource.batchReassignSamples({
          task_ids: allTaskIds,
          new_assignee: batchReassignTo.value,
        });
        const err = apiFailed(res, '批量转让失败');
        if (err) {
          message.error(err);
          return;
        }
        const cnt = res?.data?.body?.reassigned ?? 0;
        message.success(`已转让 ${cnt} 条任务`);
        batchReassignVisible.value = false;
        selectedRowKeys.value = [];
        fetchList(currentPage.value);
        fetchStats();
        fetchAssigneeStats();
      } catch {
        message.error('批量转让失败');
      } finally {
        reassigning.value = false;
      }
    };

    const reminding = ref(false);

    const pendingAssignees = computed(() =>
      assigneeStats.value
        .filter((s) => s.pending_count > 0)
        .map((s) => ({ email: s.assignee, cnt: s.pending_count })),
    );

    const doRemind = async (assignee?: string) => {
      if (!selectedExpId.value) return;
      reminding.value = true;
      try {
        const payload: Record<string, any> = {
          experimentId: selectedExpId.value,
        };
        if (filterRunId.value) payload.run_id = filterRunId.value;
        if (assignee) payload.assignee = assignee;
        const res = await LifesaverResource.remindExperiment(payload);
        const err = apiFailed(res, '催办失败');
        if (err) {
          message.warning(err);
          return;
        }
        const body = res?.data?.body ?? {};
        const reminded = body.reminded ?? 0;
        const skipped = body.skipped_rate_limited ?? 0;
        if (reminded > 0 && skipped > 0) {
          message.success(
            `已催办 ${reminded} 人，${skipped} 人 10 分钟内已催办过`,
          );
        } else if (reminded > 0) {
          message.success(
            assignee ? `已催办 ${assignee}` : `已催办 ${reminded} 人`,
          );
        } else if (skipped > 0) {
          message.warning('10 分钟内已催办过，请稍后再试');
        } else {
          message.info('当前无待催办任务');
        }
      } catch {
        message.error('催办失败');
      } finally {
        reminding.value = false;
      }
    };

    const handleSkip = (record: SampleSummary, e: Event) => {
      e.stopPropagation();
      Modal.confirm({
        title: '确认跳过',
        content: '跳过后该 Sample 的所有待审维度将被标记为已跳过，不可撤销。',
        okText: '确认跳过',
        okType: 'danger',
        cancelText: '取消',
        onOk: async () => {
          try {
            const res = await LifesaverResource.skipSample({
              runId: record.run_id,
              sampleId: record.sample_id,
              task_ids: record.task_ids ?? [],
            });
            const err = apiFailed(res, '跳过失败');
            if (err) {
              message.error(err);
              return;
            }
            message.success('已跳过');
            fetchList(currentPage.value);
            fetchStats();
            fetchAssigneeStats();
          } catch {
            message.error('跳过失败');
          }
        },
      });
    };

    const columns = computed(() => {
      const cols: any[] = [
        {
          title: 'Sample',
          dataIndex: 'sample_id',
          key: 'sample_id',
          width: 160,
          ellipsis: true,
          customRender: ({ text }: { text: string }) => (
            <code class='text-xs'>{text?.slice(0, 16)}...</code>
          ),
        },
      ];

      if (isAdminForSelected.value) {
        cols.push({
          title: '审核人',
          dataIndex: 'assignee',
          key: 'assignee',
          width: 200,
          customRender: ({ text }: { text: string | null }) => {
            if (!text) return <span class='text-gray-400'>未分配</span>;
            const name = employeeNameByMail(employeeOptions.value, text);
            const showName = name !== text;
            return (
              <div class='leading-tight py-0.5'>
                {showName && (
                  <div class='text-sm font-medium text-gray-800'>{name}</div>
                )}
                <div
                  class={
                    showName ? 'text-xs text-gray-400' : 'text-sm text-gray-700'
                  }
                >
                  {text}
                </div>
              </div>
            );
          },
        });
      }

      cols.push(
        {
          title: '维度',
          key: 'dimensions',
          width: 60,
          customRender: ({ record }: { record: SampleSummary }) =>
            record.task_count,
        },
        {
          title: '进度',
          key: 'progress',
          width: 80,
          customRender: ({ record }: { record: SampleSummary }) => (
            <span class={record.all_done ? 'text-green-600 font-medium' : ''}>
              {record.completed_count}/{record.task_count}
            </span>
          ),
        },
        {
          title: '截止时间',
          dataIndex: 'due_at',
          key: 'due_at',
          width: 150,
          customRender: ({ text }: { text: string | null }) =>
            text ? formatDateTimeMinute(text) : '—',
        },
        {
          title: '状态',
          key: 'status',
          width: 80,
          customRender: ({ record }: { record: SampleSummary }) => {
            const map: Record<string, { color: string; label: string }> = {
              open: { color: 'default', label: '待分配' },
              assigned: { color: 'processing', label: '待审' },
              completed: { color: 'success', label: '已完成' },
              expired: { color: 'error', label: '已过期' },
              skipped: { color: 'default', label: '已跳过' },
              cancelled: { color: 'warning', label: '已取消' },
            };
            const s = map[record.status] ?? {
              color: 'default',
              label: record.status,
            };
            return <Tag color={s.color}>{s.label}</Tag>;
          },
        },
      );

      cols.push({
        title: '操作',
        key: 'actions',
        width: isAdminForSelected.value ? 150 : 90,
        fixed: 'right' as const,
        customRender: ({ record }: { record: SampleSummary }) => {
          if (record.status !== 'assigned')
            return <span class='text-gray-400 text-xs'>—</span>;
          if (isAdminForSelected.value) {
            return (
              <div class='flex gap-1'>
                <Button
                  type='link'
                  size='small'
                  onClick={(e: Event) => handleReassign(record, e)}
                >
                  <SwapOutlined class='mr-0.5' />
                  重分配
                </Button>
                <Button
                  type='link'
                  size='small'
                  danger
                  onClick={(e: Event) => handleSkip(record, e)}
                >
                  <StopOutlined class='mr-0.5' />
                  跳过
                </Button>
              </div>
            );
          }
          return (
            <Button
              type='link'
              size='small'
              onClick={(e: Event) => handleReassign(record, e)}
            >
              <SwapOutlined class='mr-0.5' />
              转让
            </Button>
          );
        },
      });

      return cols;
    });

    return () => {
      if (experimentsLoading.value && !initialExperimentLoaded.value) {
        return (
          <div
            class='flex items-center justify-center min-h-screen'
            style={{ backgroundColor: 'var(--color-sidebar)' }}
          >
            <Spin size='large' />
          </div>
        );
      }

      if (experiments.value.length === 0) {
        return (
          <div
            class='p-8 min-h-screen'
            style={{ backgroundColor: 'var(--color-sidebar)' }}
          >
            <div
              class='text-2xl font-bold mb-7'
              style={{ color: 'var(--color-black)' }}
            >
              审核
            </div>
            <Empty description='暂无需要审核的实验' />
          </div>
        );
      }

      return (
        <div
          class='p-8 min-h-screen'
          style={{ backgroundColor: 'var(--color-sidebar)' }}
        >
          {/* Header with experiment selector */}
          <div class='flex items-center gap-4 mb-6'>
            <div
              class='text-2xl font-bold shrink-0'
              style={{ color: 'var(--color-black)' }}
            >
              审核
            </div>
            <Select
              v-model:value={selectedExpId.value}
              options={experimentSelectOptions.value}
              class='w-80'
              placeholder='选择实验'
              showSearch
              searchValue={experimentSearch.value}
              filterOption={false}
              loading={
                experimentsLoading.value || experimentSearchLoading.value
              }
              onSearch={handleExperimentSearch}
              notFoundContent={
                experimentsLoading.value || experimentSearchLoading.value ? (
                  <Spin size='small' />
                ) : (
                  '无匹配实验'
                )
              }
              v-slots={{
                option: ({
                  label,
                  is_admin,
                }: {
                  label: string;
                  value: string;
                  is_admin?: boolean;
                }) => (
                  <div class='flex items-center justify-between w-full'>
                    <span class='truncate mr-2'>{label}</span>
                    {is_admin && (
                      <Tag
                        color='purple'
                        style={{
                          marginRight: 0,
                          fontSize: '11px',
                          lineHeight: '18px',
                          padding: '0 5px',
                        }}
                      >
                        管理员
                      </Tag>
                    )}
                  </div>
                ),
                dropdownRender: ({ menuNode }: { menuNode: any }) => (
                  <div>
                    {menuNode}
                    {experimentTotal.value >
                      displayedExperiments.value.length && (
                      <div
                        style={{
                          padding: '6px 12px',
                          fontSize: '11px',
                          color: '#8c8c8c',
                          borderTop: '1px solid #f0f0f0',
                        }}
                      >
                        共 {experimentTotal.value}{' '}
                        个实验，输入关键字可远端搜索更多
                      </div>
                    )}
                  </div>
                ),
              }}
            />
            {runOptions.value.length > 0 && (
              <Select
                v-model:value={filterRunId.value}
                class='w-56'
                placeholder='选择执行批次'
                allowClear
              >
                {runOptions.value.map((r, idx) => (
                  <Select.Option key={r.run_id} value={r.run_id}>
                    {`第 ${runOptions.value.length - idx} 次`}
                    {r.created_at && (
                      <span class='text-xs text-gray-400 ml-2'>
                        {formatDateTimeMinute(r.created_at)}
                      </span>
                    )}
                  </Select.Option>
                ))}
              </Select>
            )}
            {isAdminForSelected.value && (
              <Tag color='purple' class='ml-1 shrink-0'>
                管理员
              </Tag>
            )}
          </div>

          {/* Table */}
          <div
            class='rounded-xl overflow-hidden'
            style={{
              backgroundColor: 'var(--color-white)',
              boxShadow: 'var(--shadow-soft)',
            }}
          >
            <div
              class='flex gap-3 px-6 py-4 items-center justify-between'
              style={{
                borderBottom: '1px solid var(--color-border)',
              }}
            >
              <div class='flex gap-3 items-center'>
                <Select
                  v-model:value={filterStatus.value}
                  options={STATUS_OPTIONS}
                  class='w-32'
                />
                {isAdminForSelected.value && (
                  <AutoComplete
                    v-model:value={filterAssignee.value}
                    options={assigneeFilterOptions.value}
                    placeholder='搜索全部审核人...'
                    allowClear
                    filterOption={filterEmployeeSelectOption}
                    class='w-56'
                  />
                )}
                {selectedRowKeys.value.length > 0 && (
                  <Button
                    type='primary'
                    size='small'
                    onClick={() => {
                      batchReassignTo.value = '';
                      batchReassignVisible.value = true;
                    }}
                  >
                    <SwapOutlined class='mr-1' />
                    批量转让（{selectedRowKeys.value.length}）
                  </Button>
                )}
                {isAdminForSelected.value &&
                  pendingAssignees.value.length > 0 && (
                    <Dropdown
                      trigger={['click']}
                      v-slots={{
                        overlay: () => (
                          <Menu>
                            <Menu.Item key='all' onClick={() => doRemind()}>
                              <span class='font-medium'>催办全部</span>
                              <span class='text-xs text-gray-400 ml-2'>
                                {pendingAssignees.value.length} 人
                              </span>
                            </Menu.Item>
                            <Menu.Divider />
                            {pendingAssignees.value.map((a) => {
                              const name = employeeNameByMail(
                                employeeOptions.value,
                                a.email,
                              );
                              return (
                                <Menu.Item
                                  key={a.email}
                                  onClick={() => doRemind(a.email)}
                                >
                                  <span>
                                    {name !== a.email ? name : a.email}
                                  </span>
                                  <span class='text-xs text-gray-400 ml-2'>
                                    {a.cnt} 条待审
                                  </span>
                                </Menu.Item>
                              );
                            })}
                          </Menu>
                        ),
                      }}
                    >
                      <Button size='small' loading={reminding.value}>
                        <BellOutlined class='mr-1' />
                        催办
                      </Button>
                    </Dropdown>
                  )}
              </div>
              {isAdminForSelected.value &&
                !statsLoading.value &&
                stats.value.total > 0 &&
                (() => {
                  const done =
                    (stats.value.completed || 0) +
                    (stats.value.expired || 0) +
                    (stats.value.skipped || 0) +
                    (stats.value.cancelled || 0);
                  const t = stats.value.total;
                  const pct = Math.round((done / t) * 100);
                  return (
                    <div class='flex items-center gap-2'>
                      <span
                        class='text-xs'
                        style={{
                          color: 'rgba(0,0,0,0.45)',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        完成进度
                      </span>
                      <div
                        style={{
                          width: '100px',
                          height: '6px',
                          borderRadius: '3px',
                          backgroundColor: '#f0f0f0',
                          overflow: 'hidden',
                        }}
                      >
                        <div
                          style={{
                            width: `${pct}%`,
                            height: '100%',
                            borderRadius: '3px',
                            backgroundColor:
                              pct === 100 ? '#52c41a' : '#1890ff',
                            transition: 'width 0.3s',
                          }}
                        />
                      </div>
                      <span
                        class='text-xs font-medium tabular-nums'
                        style={{
                          color: 'rgba(0,0,0,0.65)',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {done}/{t}（{pct}%）
                      </span>
                    </div>
                  );
                })()}
            </div>

            <Table
              columns={columns.value}
              dataSource={items.value}
              rowKey={(r: SampleSummary) =>
                `${r.run_id}_${r.sample_id}_${
                  r.assignee ?? r.task_ids?.[0] ?? 'unassigned'
                }`
              }
              loading={loading.value}
              scroll={{ x: 700 }}
              rowSelection={{
                selectedRowKeys: selectedRowKeys.value,
                onChange: (keys: string[]) => {
                  selectedRowKeys.value = keys;
                },
                getCheckboxProps: (record: SampleSummary) => ({
                  disabled: record.status !== 'assigned',
                }),
              }}
              pagination={{
                current: currentPage.value,
                pageSize: PAGE_SIZE,
                total: total.value,
                showSizeChanger: false,
                showTotal: (n: number) => `共 ${n} 条`,
                onChange: (page: number) => fetchList(page),
              }}
              customRow={(record: SampleSummary, index: number) => ({
                class: 'cursor-pointer hover:bg-gray-50',
                onClick: () => openDrawer(index ?? 0),
              })}
              locale={{ emptyText: <Empty description='暂无审核任务' /> }}
            />
          </div>

          {/* Drawer */}
          <ReviewDrawer
            open={drawerOpen.value}
            onUpdate:open={(v: boolean) => {
              drawerOpen.value = v;
            }}
            samples={drawerSamples.value}
            currentIndex={drawerIndex.value}
            onUpdate:currentIndex={(v: number) => {
              drawerIndex.value = v;
            }}
            readonly={
              !isAdminForSelected.value &&
              !items.value[drawerIndex.value]?.is_mine
            }
            onSubmitted={onSubmitted}
            onRequest-next-page={onRequestNextPage}
          />

          {/* Reassign modal */}
          <Modal
            open={reassignVisible.value}
            title='重新分配审核人'
            okText='确认分配'
            cancelText='取消'
            confirmLoading={reassigning.value}
            onOk={doReassign}
            onCancel={() => {
              reassignVisible.value = false;
            }}
          >
            <div class='py-4'>
              <div class='text-sm text-gray-500 mb-3'>
                将 Sample{' '}
                <code>{reassignTarget.value?.sample_id?.slice(0, 16)}</code> 从
                <strong> {reassignTarget.value?.assignee} </strong>
                转给：
              </div>
              <Select
                v-model:value={reassignTo.value}
                showSearch
                optionFilterProp='label'
                filterOption={filterEmployeeSelectOption}
                placeholder='搜索并选择新审核人'
                options={buildEmployeeMailSelectOptions(employeeOptions.value)}
                class='w-full'
                listHeight={320}
              />
            </div>
          </Modal>

          {/* Batch reassign modal */}
          <Modal
            open={batchReassignVisible.value}
            title={`批量转让（${selectedRowKeys.value.length} 条）`}
            okText='确认转让'
            cancelText='取消'
            confirmLoading={reassigning.value}
            onOk={doBatchReassign}
            onCancel={() => {
              batchReassignVisible.value = false;
            }}
          >
            <div class='py-4'>
              <div class='text-sm text-gray-500 mb-3'>
                将选中的 {selectedRowKeys.value.length} 条待审任务转给：
              </div>
              <Select
                v-model:value={batchReassignTo.value}
                showSearch
                optionFilterProp='label'
                filterOption={filterEmployeeSelectOption}
                placeholder='搜索并选择新审核人'
                options={buildEmployeeMailSelectOptions(employeeOptions.value)}
                class='w-full'
                listHeight={320}
              />
            </div>
          </Modal>
        </div>
      );
    };
  },
});
