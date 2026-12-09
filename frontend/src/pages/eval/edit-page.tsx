/**
 * Edit-experiment page (``/experiment/:id/edit``). Hosts the page chrome
 * (top bar with experiment meta line, info banner, left timeline nav,
 * bottom action bar) and mounts the controlled ``ExperimentForm`` in
 * edit mode + the AI assist panel. Submit PUTs to ``/experiments/:id``.
 *
 * Active-run precondition is checked at the entry points (实验主页 / 列
 * 表页编辑按钮) via ``guardEditWithActiveRun``, and the backend's PUT
 * handler is the final authority. We don't repeat the check here to
 * avoid a flash of either a loading spinner or a full-page block card
 * on every edit nav. If a run starts after the user navigates in, the
 * backend's CONFLICT response is surfaced as ``message.error`` below.
 *
 * D-phase additions (vs. C3 baseline) — same as create-page minus
 * copy-from. Edit-page draft has a per-experiment key, and is restored
 * via a "恢复草稿" button rather than auto-applied (avoids overwriting
 * the authoritative server spec on mount).
 */
import { ArrowLeftOutlined, CheckOutlined, CloseOutlined, RobotOutlined } from '@ant-design/icons-vue';
import { Alert, Button, Empty, Spin, message } from 'ant-design-vue';
import {
  computed,
  defineComponent,
  onMounted,
  onUnmounted,
  reactive,
  ref,
  watch,
} from 'vue';
import { useRoute, useRouter } from 'vue-router';

import LifesaverResource from '@/resources/lifesaver';
import { userCanViewEvalCenter } from '@/utils/eval-center-permission';

import ExperimentForm, {
  type ExperimentFormValue,
} from './components/ExperimentForm';
import ExperimentHarnessPanel, {
  type ExperimentDialogSnapshot,
} from './components/ExperimentHarnessPanel';
import { applyExperimentPatch } from './components/applyExperimentPatch';
import { formatDateTimeMinute } from './constants';
import {
  fromExperimentFormValue,
  makeEmptyExperimentFormValue,
  reviveDraftFormValue,
  toExperimentFormValue,
  validateExperimentFormValue,
} from './experimentFormHydrate';
import { EXPERIMENT_LIST_PATH, experimentDetailPath } from './routes';
import { styles } from './styles';

const v = (name: string) => `var(${name})`;

const NAV_SECTIONS = [
  { id: 'section-basic', label: '基本信息' },
  { id: 'section-sampler', label: '采样配置' },
  { id: 'section-evaluators', label: '评估器' },
  { id: 'section-result', label: '结果配置' },
];

// ── Draft persistence ────────────────────────────────────────────────
const DRAFT_KEY_BASE = 'atticus:experiment-form-draft:edit';
const DRAFT_VERSION = 1;
const DRAFT_DEBOUNCE_MS = 500;
const AI_TIP_KEY = 'atticus:experiment-form-ai-tip-dismissed';

interface ExperimentDraft {
  version: number;
  savedAt: number;
  formValue: ExperimentFormValue;
  panelOpen: boolean;
  dialogSnapshot: ExperimentDialogSnapshot | null;
}

function readDraft(experimentId: string): ExperimentDraft | null {
  try {
    const raw = localStorage.getItem(`${DRAFT_KEY_BASE}:${experimentId}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || parsed.version !== DRAFT_VERSION) return null;
    return parsed as ExperimentDraft;
  } catch {
    return null;
  }
}

function clearDraft(experimentId: string) {
  try {
    localStorage.removeItem(`${DRAFT_KEY_BASE}:${experimentId}`);
  } catch {
    /* ignore */
  }
}

export default defineComponent({
  name: 'ExperimentEditPage',
  setup() {
    const router = useRouter();
    const route = useRoute();
    const experimentId = ref<string>((route.params.id as string) || '');
    const canView = ref(false);
    const permissionLoaded = ref(false);
    const submitting = ref(false);
    const pageLoading = ref(false);
    const value = ref<ExperimentFormValue>(makeEmptyExperimentFormValue());
    const activeSection = ref('section-basic');
    const formRef = ref<any>(null);

    // ── D-phase: AI panel state ──
    const panelOpen = ref(false);
    const dialogSnapshot = ref<ExperimentDialogSnapshot | null>(null);
    const panelResetKey = ref(0);
    const showAiTip = ref(false);
    let aiTipTimer: ReturnType<typeof setTimeout> | null = null;

    /** Experiment meta surfaced in the top bar / preserved on PUT. */
    const experimentMeta = reactive({
      experiment_id: '',
      created_by: '',
      created_at: '',
      admins: [] as string[],
      is_admin: false,
    });

    /** Whether a *recoverable* draft was found at mount (i.e. one that
     *  meaningfully differs from the freshly-loaded server spec).
     *  This is independent of whether the page is currently auto-saving
     *  to localStorage — auto-save writes happen for every edit (so a
     *  refresh restores), but they should not surface the "recover
     *  draft" banner, otherwise typing in the AI panel makes the banner
     *  re-appear referencing the user's own current edits. */
    const draftRecoverable = ref(false);
    let pendingDraft: ExperimentDraft | null = null;

    /** Suppresses the auto-save watcher during programmatic hydration
     *  (loadExperiment / applyDraft / clearDraft). Without this, the
     *  hydrate write would itself trigger a save and create a
     *  "phantom draft" identical to the server spec — surfacing the
     *  recover banner on every fresh entry. */
    let suppressDraftSave = true;

    /** Stable JSON-shape comparison for deciding whether a recovered
     *  draft is meaningfully different from the freshly-hydrated server
     *  spec. We canonicalise via ``fromExperimentFormValue`` (which is
     *  what we'd POST anyway) so cosmetic differences in the form
     *  (e.g. dayjs object identity) don't count as "modified". */
    const formValueShape = (fv: ExperimentFormValue): string => {
      try {
        const body = fromExperimentFormValue(fv);
        return JSON.stringify({
          name: body.name,
          description: body.description,
          datasource: body.datasource,
          sample_datasource: body.sample_datasource,
          eval_datasource: body.eval_datasource,
          spec: body.spec,
        });
      } catch {
        return '';
      }
    };

    // ── Observer ──
    let observer: IntersectionObserver | null = null;
    const setupObserver = () => {
      observer?.disconnect();
      observer = new IntersectionObserver(
        (entries) => {
          for (const e of entries) {
            if (e.isIntersecting) activeSection.value = e.target.id;
          }
        },
        { root: null, rootMargin: '-20% 0px -60% 0px', threshold: 0 },
      );
      for (const sec of NAV_SECTIONS) {
        const el = document.getElementById(sec.id);
        if (el) observer.observe(el);
      }
    };
    onUnmounted(() => {
      observer?.disconnect();
      if (aiTipTimer) clearTimeout(aiTipTimer);
      if (draftSaveTimer) clearTimeout(draftSaveTimer);
    });
    const scrollToSection = (id: string) => {
      const el = document.getElementById(id);
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      activeSection.value = id;
    };

    // ── Section "done" judge ──
    const sectionDone = (id: string): boolean => {
      const fv = value.value;
      if (id === 'section-basic') return !!(fv.basic.name?.trim() && fv.basic.datasource);
      if (id === 'section-sampler') {
        return !!(fv.sampler.time_range?.[0] && fv.sampler.time_range?.[1]);
      }
      if (id === 'section-evaluators') return fv.pairs.length > 0;
      if (id === 'section-result') return true;
      return false;
    };

    const loadExperiment = async () => {
      const id = experimentId.value;
      if (!id) return;
      pageLoading.value = true;
      suppressDraftSave = true;
      try {
        const res = await LifesaverResource.getExperiment({ experimentId: id });
        const exp = res?.data?.body;
        if (!exp) {
          message.error('实验不存在');
          return;
        }
        experimentMeta.experiment_id = exp.experiment_id ?? id;
        experimentMeta.created_by = exp.created_by ?? '';
        experimentMeta.created_at = exp.created_at ?? '';
        experimentMeta.admins = Array.isArray(exp.admins) ? [...exp.admins] : [];
        experimentMeta.is_admin = !!exp.is_admin;
        value.value = toExperimentFormValue(exp);
        serverShape = formValueShape(value.value);

        // Check if a draft exists for this experiment. Compare the draft
        // form-value against the freshly-hydrated server spec; if they
        // serialise to the same payload, the draft is a phantom (left
        // over from a prior visit where the user didn't actually edit
        // anything) — clear it silently rather than asking the user to
        // recover it.
        const draft = readDraft(experimentMeta.experiment_id);
        if (draft) {
          // Revive draft before any shape compare — fromExperimentFormValue
          // calls dayjs methods on time_range which would throw on raw
          // strings from JSON.parse.
          draft.formValue = reviveDraftFormValue(draft.formValue);
          const sameShape =
            formValueShape(draft.formValue) === formValueShape(value.value);
          const dialogHasUserMsg = !!draft.dialogSnapshot?.messages?.some(
            (m) => m.role === 'user',
          );
          if (sameShape && !dialogHasUserMsg) {
            clearDraft(experimentMeta.experiment_id);
            pendingDraft = null;
            draftRecoverable.value = false;
          } else {
            pendingDraft = draft;
            draftRecoverable.value = true;
          }
        }
      } catch {
        message.error('加载实验详情失败');
      } finally {
        pageLoading.value = false;
        // Re-enable auto-save on the next tick so the hydrate write
        // doesn't itself trigger a save.
        setTimeout(() => {
          suppressDraftSave = false;
        }, 0);
      }
    };

    onMounted(async () => {
      canView.value = await userCanViewEvalCenter();
      permissionLoaded.value = true;
      if (!canView.value) return;
      await loadExperiment();

      // First-time AI tip — only when no draft is restored.
      if (!localStorage.getItem(AI_TIP_KEY) && !panelOpen.value) {
        showAiTip.value = true;
        aiTipTimer = setTimeout(() => {
          showAiTip.value = false;
        }, 10000);
      }

      setTimeout(setupObserver, 300);
    });

    // ── Draft auto-save ──
    let draftSaveTimer: ReturnType<typeof setTimeout> | null = null;
    /** Server spec shape captured at hydrate time. We refuse to write a
     *  draft if the current form value still matches the server — prevents
     *  the "phantom draft" problem where opening + closing the page
     *  silently leaves a draft identical to what's already saved. */
    let serverShape = '';
    const saveDraftSoon = () => {
      if (suppressDraftSave) return;
      const id = experimentMeta.experiment_id;
      if (!id) return;
      if (draftSaveTimer) clearTimeout(draftSaveTimer);
      draftSaveTimer = setTimeout(() => {
        const sameAsServer = formValueShape(value.value) === serverShape;
        const dialogHasUserMsg = !!dialogSnapshot.value?.messages?.some(
          (m) => m.role === 'user',
        );
        if (sameAsServer && !dialogHasUserMsg) {
          // Nothing to save — and proactively clear any stale draft so
          // we don't keep one around indefinitely. Also dismisses the
          // recover banner if it was up (mount-time banner becomes moot
          // once the user's working state matches server again).
          clearDraft(id);
          draftRecoverable.value = false;
          return;
        }
        const d: ExperimentDraft = {
          version: DRAFT_VERSION,
          savedAt: Date.now(),
          formValue: value.value,
          panelOpen: panelOpen.value,
          dialogSnapshot: dialogSnapshot.value,
        };
        try {
          localStorage.setItem(`${DRAFT_KEY_BASE}:${id}`, JSON.stringify(d));
          // Note: do NOT flip ``draftRecoverable`` to true here — the
          // banner is for "found a draft from a previous visit", not
          // "you just typed something". Auto-save is silent so refresh
          // can restore, without surfacing UI noise on every keystroke.
        } catch {
          /* quota / private mode → ignore */
        }
      }, DRAFT_DEBOUNCE_MS);
    };
    watch(
      [value, panelOpen, dialogSnapshot] as const,
      () => saveDraftSoon(),
      { deep: true },
    );

    const onApplyDraft = () => {
      if (!pendingDraft) return;
      suppressDraftSave = true;
      try {
        value.value = reviveDraftFormValue(pendingDraft.formValue);
        panelOpen.value = !!pendingDraft.panelOpen;
        dialogSnapshot.value = pendingDraft.dialogSnapshot;
        panelResetKey.value += 1;
        message.success('已恢复草稿');
      } catch {
        message.error('草稿格式异常，已忽略');
      } finally {
        pendingDraft = null;
        draftRecoverable.value = false;
        setTimeout(() => {
          suppressDraftSave = false;
        }, 0);
      }
    };

    const onClearDraft = () => {
      if (experimentMeta.experiment_id) clearDraft(experimentMeta.experiment_id);
      pendingDraft = null;
      draftRecoverable.value = false;
      panelOpen.value = false;
      dialogSnapshot.value = null;
      panelResetKey.value += 1;
      message.success('草稿已清空');
    };

    // ── D-phase: AI patch apply ──
    const onPatchApply = (patch: any) => {
      const result = applyExperimentPatch(value.value, patch);
      value.value = result.next;
      formRef.value?.highlightPaths(result.changedPaths, result.changedPaths[0]);
    };

    const onPanelOpen = () => {
      panelOpen.value = true;
      showAiTip.value = false;
      if (aiTipTimer) clearTimeout(aiTipTimer);
      try {
        localStorage.setItem(AI_TIP_KEY, '1');
      } catch {
        /* ignore */
      }
    };
    const onPanelClose = () => {
      panelOpen.value = false;
    };
    const dismissAiTip = () => {
      showAiTip.value = false;
      if (aiTipTimer) clearTimeout(aiTipTimer);
      try {
        localStorage.setItem(AI_TIP_KEY, '1');
      } catch {
        /* ignore */
      }
    };

    // ── Submit ──
    const handleSubmit = async () => {
      const result = validateExperimentFormValue(value.value);
      if (!result.ok) {
        message.warning(result.message);
        scrollToSection(result.section);
        if (typeof result.pairIndex === 'number') {
          value.value = { ...value.value, expanded_pair_index: result.pairIndex };
        }
        return;
      }

      const editId = experimentId.value.trim();
      if (!editId) {
        message.error('缺少 experiment_id，无法编辑');
        return;
      }

      submitting.value = true;
      try {
        const body = fromExperimentFormValue(value.value);
        const payload: any = {
          experimentId: editId,
          name: body.name,
          description: body.description,
          datasource: body.datasource,
          sample_datasource: body.sample_datasource,
          eval_datasource: body.eval_datasource,
          spec: body.spec,
          admins: experimentMeta.admins ?? [],
        };
        const res = await LifesaverResource.updateExperiment(payload);
        const st = res?.data?.status;
        if (st && st.code !== 0) {
          message.error(st.detail || '保存失败');
          return;
        }
        clearDraft(editId);
        message.success('实验已更新');
        router.push(experimentDetailPath(editId));
      } catch {
        message.error('保存失败，请检查网络连接');
      } finally {
        submitting.value = false;
      }
    };

    /** Sidebar item — see create-page for the full state-color rationale.
     *  4 states: pending / done / active / active+done. All in the
     *  page-wide purple palette (no semaphore green). */
    const renderSidebarItem = (sec: { id: string; label: string }, idx: number) => {
      const isActive = activeSection.value === sec.id;
      const isLast = idx === NAV_SECTIONS.length - 1;
      const done = sectionDone(sec.id);
      const cnt = sec.id === 'section-evaluators' ? value.value.pairs.length : 0;

      let circleBg: string;
      let circleBorder: string;
      let circleColor: string;
      if (isActive) {
        circleBg = v('--color-primary');
        circleBorder = v('--color-primary');
        circleColor = '#fff';
      } else if (done) {
        circleBg = '#f3f0ff';
        circleBorder = '#d6cffd';
        circleColor = '#6c5ce7';
      } else {
        circleBg = '#fff';
        circleBorder = v('--color-border');
        circleColor = v('--color-gray');
      }
      const circleContent = done
        ? <CheckOutlined style={{ fontSize: '10px' }} />
        : (idx + 1);

      return (
        <div key={sec.id} style={{ display: 'flex', cursor: 'pointer' }} onClick={() => scrollToSection(sec.id)}>
          <div style={{ width: '24px', flexShrink: '0', display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
            <div style={{
              width: '18px', height: '18px', borderRadius: '50%',
              background: circleBg, border: `2px solid ${circleBorder}`,
              color: circleColor, fontSize: '10px', fontWeight: '600',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              flexShrink: '0', marginTop: '2px', transition: 'all 0.2s',
              boxShadow: isActive ? '0 0 0 3px rgba(108,92,231,0.12)' : 'none',
            }}>
              {circleContent}
            </div>
            {!isLast && <div style={{ width: '1.5px', flex: '1', minHeight: '28px', background: v('--color-border'), marginTop: '4px', marginBottom: '4px' }} />}
          </div>
          <div style={{
            fontSize: '13px', paddingBottom: isLast ? '0' : '22px',
            paddingLeft: '10px', paddingTop: '2px',
            color: isActive ? v('--color-black') : v('--color-gray'),
            fontWeight: isActive ? '600' : '400',
            transition: 'color 0.15s', lineHeight: '1.4',
            borderLeft: isActive ? `2px solid ${v('--color-primary')}` : '2px solid transparent',
            marginLeft: isActive ? '-2px' : '0',
            paddingRight: '10px',
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
          }}>
            {sec.label}
            {cnt > 0 && <span style={{
              marginLeft: '6px', fontSize: '10px', display: 'inline-block', minWidth: '16px',
              textAlign: 'center', padding: '0 4px', lineHeight: '16px', borderRadius: '8px',
              background: isActive ? v('--color-primary') : v('--color-border'),
              color: isActive ? '#fff' : v('--color-gray'), fontWeight: '700',
            }}>{cnt}</span>}
          </div>
        </div>
      );
    };

    // ── Main render ──
    return () => {
      if (!permissionLoaded.value) {
        return (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: '100vh' }}>
            <Spin size="large" />
          </div>
        );
      }
      if (!canView.value) {
        return (
          <div style={styles.container}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', paddingTop: '120px' }}>
              <Empty description="暂无权限查看评测中心，请联系管理员配置 eval_center_viewers" />
            </div>
          </div>
        );
      }

      return (
        <div style={{ minHeight: 'calc(100vh - 64px)', backgroundColor: v('--color-sidebar'), display: 'flex', flexDirection: 'column', position: 'relative' }}>
          {pageLoading.value && (
            <div style={{ position: 'absolute', inset: '0', zIndex: 20, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(255,255,255,0.6)', backdropFilter: 'blur(2px)', borderRadius: '8px' }}>
              <Spin size="large" />
            </div>
          )}

          {/* Top Bar */}
          <div style={{ position: 'sticky', top: '0', zIndex: 10, display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '12px', padding: '10px 28px', backgroundColor: 'rgba(255,255,255,0.92)', backdropFilter: 'blur(12px)', borderBottom: `1px solid ${v('--color-border')}` }}>
            <button
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '13px', color: v('--color-gray'), cursor: 'pointer', border: 'none', background: 'none', padding: '4px 8px', borderRadius: '6px' }}
              onClick={() => router.push(EXPERIMENT_LIST_PATH)}
            >
              <ArrowLeftOutlined style={{ fontSize: '12px' }} />返回实验列表
            </button>
            <div style={{ width: '1px', height: '16px', background: v('--color-border') }} />
            <span style={{ fontSize: '15px', fontWeight: '600', color: v('--color-black') }}>编辑实验</span>
            {experimentMeta.created_at && (
              <span style={{ fontSize: '12px', color: v('--color-gray'), marginLeft: 'auto' }}>
                {experimentMeta.created_by && <span>{experimentMeta.created_by} · </span>}
                {formatDateTimeMinute(experimentMeta.created_at)}
                {experimentMeta.experiment_id && <span> · {experimentMeta.experiment_id}</span>}
              </span>
            )}
          </div>

          {/* Banners (only render when there's something actionable —
              the previous "变更仅对新启动的 Run 生效" hint was permanently
              shown, which crowded the alert above the form). The
              "spec_snapshot" caveat belongs in docs / a help tooltip on
              the save button, not as a page-level banner. */}
          {draftRecoverable.value && (
            <div style={{ padding: '12px 28px 0' }}>
              <Alert
                type="warning"
                showIcon
                banner
                style={{ borderRadius: '8px' }}
                message={
                  <span>
                    检测到本实验有未保存的草稿。
                    <Button size="small" type="link" onClick={onApplyDraft}>恢复草稿</Button>
                    <Button size="small" type="link" onClick={onClearDraft}>清空草稿</Button>
                  </span>
                }
              />
            </div>
          )}

          {/* Body: sidebar + main + (optional) AI panel.
              Timeline collapses when the AI panel is open — see
              create-page for rationale. */}
          <div style={{ flex: '1', display: 'flex', alignItems: 'flex-start', padding: '24px 28px 80px', gap: panelOpen.value ? '0' : '20px', transition: 'gap 0.25s ease' }}>
            <div style={{
              width: panelOpen.value ? '0' : '160px',
              flexShrink: '0',
              position: 'sticky',
              top: '72px',
              opacity: panelOpen.value ? 0 : 1,
              overflow: 'hidden',
              transition: 'width 0.25s ease, opacity 0.2s ease',
              pointerEvents: panelOpen.value ? 'none' : 'auto',
            }}>
              {NAV_SECTIONS.map(renderSidebarItem)}
            </div>
            <div style={{ flex: '1', minWidth: '0', display: 'flex', gap: '20px' }}>
              <div style={{ flex: '1', minWidth: '0' }}>
                <ExperimentForm
                  ref={formRef}
                  value={value.value}
                  onChange={(next: ExperimentFormValue) => { value.value = next; }}
                  submitMode="edit"
                  aiPanelOpen={panelOpen.value}
                />
              </div>
              {panelOpen.value && (
                <div style={{
                  flex: '0 0 38%',
                  minWidth: '360px',
                  maxWidth: '480px',
                  position: 'sticky',
                  /* See create-page for the height rationale — old
                     ``calc(100vh - 140px)`` left the ChatInput below
                     the fold on first paint. */
                  top: '72px',
                  alignSelf: 'flex-start',
                  height: 'calc(100vh - 200px)',
                  border: '1px solid #ece9fa',
                  borderRadius: '10px',
                  overflow: 'hidden',
                  backgroundColor: '#fff',
                  boxShadow: '0 4px 16px rgba(108,92,231,0.08)',
                }}>
                  <ExperimentHarnessPanel
                    key={`experiment-harness-edit-${experimentMeta.experiment_id}-${panelResetKey.value}`}
                    mode="edit"
                    snapshot={value.value as unknown as Record<string, any>}
                    initialDialogSnapshot={dialogSnapshot.value}
                    onPatchApply={onPatchApply}
                    onClose={onPanelClose}
                    onDialogSnapshotChange={(snap: ExperimentDialogSnapshot) => { dialogSnapshot.value = snap; }}
                  />
                </div>
              )}
            </div>
          </div>

          {/* AI panel toggle — edge-attached "tab" form, see create-page
              for the rationale. The preview-drawer toggle in
              ExperimentForm hides itself when this panel is open so we
              don't double-up on the right edge. */}
          <div
            onClick={panelOpen.value ? onPanelClose : onPanelOpen}
            role="button"
            aria-label={panelOpen.value ? '收起 AI 助填' : '打开 AI 助填'}
            title={panelOpen.value ? '收起 AI 助填' : '打开 AI 助填'}
            style={{
              position: 'fixed',
              right: '0',
              top: '50%',
              transform: 'translateY(-50%)',
              zIndex: 1002,
              width: '32px',
              height: '64px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              background: panelOpen.value
                ? '#6C5CE7'
                : 'rgba(108,92,231,0.85)',
              color: '#fff',
              borderRadius: '8px 0 0 8px',
              cursor: 'pointer',
              boxShadow: '-2px 0 8px rgba(0,0,0,0.10)',
              transition: 'background 0.2s',
            }}
            onMouseenter={(e: MouseEvent) => {
              (e.currentTarget as HTMLElement).style.background = '#6C5CE7';
            }}
            onMouseleave={(e: MouseEvent) => {
              if (panelOpen.value) return;
              (e.currentTarget as HTMLElement).style.background = 'rgba(108,92,231,0.85)';
            }}
          >
            <RobotOutlined style={{ fontSize: '14px' }} />
          </div>
          {showAiTip.value && !panelOpen.value && (
            <div
              style={{
                position: 'fixed',
                right: '40px',
                top: 'calc(50% - 32px)',
                zIndex: 1003,
                background: '#1a1a2e',
                color: '#fff',
                padding: '7px 10px 7px 12px',
                borderRadius: '6px',
                fontSize: '12px',
                display: 'flex',
                alignItems: 'center',
                gap: '8px',
                boxShadow: '0 4px 14px rgba(0,0,0,0.18)',
                maxWidth: '220px',
                whiteSpace: 'nowrap',
              }}
            >
              <span>💡 试试 AI 帮你调整实验</span>
              <button
                onClick={dismissAiTip}
                style={{ background: 'none', border: 'none', color: '#bfbfbf', cursor: 'pointer', padding: '0', fontSize: '11px' }}
              >
                <CloseOutlined />
              </button>
            </div>
          )}

          {/* Bottom Bar */}
          <div style={{ position: 'fixed', bottom: '0', left: '0', right: '0', zIndex: 10, display: 'flex', justifyContent: 'flex-end', alignItems: 'center', gap: '10px', padding: '10px 28px', background: 'rgba(255,255,255,0.92)', backdropFilter: 'blur(12px)', borderTop: `1px solid ${v('--color-border')}` }}>
            <Button
              onClick={() => {
                const editId = experimentId.value.trim();
                router.push(editId ? experimentDetailPath(editId) : EXPERIMENT_LIST_PATH);
              }}
            >取消</Button>
            <Button type="primary" loading={submitting.value} onClick={handleSubmit}>保存</Button>
          </div>
        </div>
      );
    };
  },
});
