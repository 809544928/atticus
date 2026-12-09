/**
 * Create-experiment page (``/experiment/create``). Hosts the page chrome
 * (top bar, info banner, left timeline nav, bottom action bar) and
 * mounts the controlled ``ExperimentForm`` + the AI assist panel.
 *
 * Optional ``?copyFrom=<id>`` query — hydrates the form from an existing
 * experiment via ``toExperimentFormValue(exp, { forCopy: true })``
 * (regenerates evaluator IDs, appends "(副本)" to the name) AND passes
 * a ``copy_source`` marker to the AI panel so the harness skill (§1.5)
 * detects the copy-create scenario.
 *
 * D-phase additions (vs. C3 baseline):
 *  - FAB → ExperimentHarnessPanel (right-slide 38% width, dismisses FAB)
 *  - Patch application via applyExperimentPatch (with dirty-array
 *    overwrite-banner conflict flow)
 *  - Field-level highlight + auto-scroll after each patch
 *  - localStorage draft persistence (form value + dialog snapshot)
 *  - First-time AI tip bubble above the FAB
 *  - Sidebar timeline upgraded to "numbered circle + done check" style
 */
import { ArrowLeftOutlined, RobotOutlined, CheckOutlined, CloseOutlined } from '@ant-design/icons-vue';
import { Alert, Button, Empty, Spin, message } from 'ant-design-vue';
import {
  computed,
  defineComponent,
  onMounted,
  onUnmounted,
  ref,
  watch,
} from 'vue';
import { useRoute, useRouter } from 'vue-router';

import LifesaverResource from '@/resources/lifesaver';
import { userCanViewEvalCenter } from '@/utils/eval-center-permission';
import { fetchCurrentUser } from '@/utils/user-cache';

import ExperimentForm, {
  type ExperimentFormValue,
} from './components/ExperimentForm';
import ExperimentHarnessPanel, {
  type ExperimentDialogSnapshot,
} from './components/ExperimentHarnessPanel';
import { applyExperimentPatch } from './components/applyExperimentPatch';
import {
  fromExperimentFormValue,
  makeEmptyExperimentFormValue,
  reviveDraftFormValue,
  toExperimentFormValue,
  validateExperimentFormValue,
} from './experimentFormHydrate';
import { EXPERIMENT_LIST_PATH } from './routes';
import { styles } from './styles';

const v = (name: string) => `var(${name})`;

const NAV_SECTIONS = [
  { id: 'section-basic', label: '基本信息' },
  { id: 'section-sampler', label: '采样配置' },
  { id: 'section-evaluators', label: '评估器' },
  { id: 'section-result', label: '结果配置' },
];

// ── Draft persistence ────────────────────────────────────────────────
const DRAFT_KEY = 'atticus:experiment-form-draft:new';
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

function readDraft(): ExperimentDraft | null {
  try {
    const raw = localStorage.getItem(DRAFT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || parsed.version !== DRAFT_VERSION) return null;
    return parsed as ExperimentDraft;
  } catch {
    return null;
  }
}

function clearDraft() {
  try {
    localStorage.removeItem(DRAFT_KEY);
  } catch {
    /* ignore */
  }
}

function draftHasContent(d: ExperimentDraft): boolean {
  const fv = d.formValue;
  if (fv.basic.name?.trim()) return true;
  if (fv.basic.description?.trim()) return true;
  if (fv.basic.datasource) return true;
  if (fv.pairs.length > 0) return true;
  if (d.dialogSnapshot?.messages?.some((m) => m.role === 'user')) return true;
  return false;
}

/** Same predicate as ``draftHasContent`` but applied to a live form
 *  value — used by the auto-save watcher to refuse to write a draft
 *  for an empty / pristine form. */
function formValueHasContent(
  fv: ExperimentFormValue,
  dialog: ExperimentDialogSnapshot | null,
): boolean {
  if (fv.basic.name?.trim()) return true;
  if (fv.basic.description?.trim()) return true;
  if (fv.basic.datasource) return true;
  if (fv.pairs.length > 0) return true;
  if (dialog?.messages?.some((m) => m.role === 'user')) return true;
  return false;
}

export default defineComponent({
  name: 'ExperimentCreatePage',
  setup() {
    const router = useRouter();
    const route = useRoute();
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

    // ── D-phase: copy-source marker (passed to AI panel for §1.5) ──
    const copySource = ref<{
      experiment_id: string;
      name: string;
      original_description?: string;
    } | null>(null);

    // ── Draft restoration banner (shown when a draft is recovered) ──
    const draftRestored = ref(false);
    const draftAvailable = ref(false);

    // Synchronous draft restore (must happen before first render so the
    // form mounts with the restored value, not empty-then-overwrite).
    {
      const draft = readDraft();
      if (draft && draftHasContent(draft)) {
        try {
          // Revive dayjs objects on the time_range tuple — JSON serialise
          // turned them into ISO strings, and AntD RangePicker calls
          // .isAfter() on each end (would crash the page otherwise).
          value.value = reviveDraftFormValue(draft.formValue);
          panelOpen.value = !!draft.panelOpen;
          dialogSnapshot.value = draft.dialogSnapshot;
          draftRestored.value = true;
          draftAvailable.value = true;
        } catch {
          /* malformed draft → ignore */
        }
      }
    }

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

    // ── Section "done" judge (drives the sidebar's checkmark state) ──
    const sectionDone = (id: string): boolean => {
      const fv = value.value;
      if (id === 'section-basic') return !!(fv.basic.name?.trim() && fv.basic.datasource);
      if (id === 'section-sampler') {
        return !!(fv.sampler.time_range?.[0] && fv.sampler.time_range?.[1]);
      }
      if (id === 'section-evaluators') return fv.pairs.length > 0;
      if (id === 'section-result') return true; // optional section
      return false;
    };

    // ── Copy-source loader ──
    const loadCopySource = async () => {
      const copyFrom = route.query.copyFrom as string | undefined;
      if (!copyFrom?.trim()) return;
      pageLoading.value = true;
      try {
        const res = await LifesaverResource.getExperiment({
          experimentId: copyFrom.trim(),
        });
        const exp = res?.data?.body;
        if (!exp) {
          message.error('源实验不存在');
          return;
        }
        value.value = toExperimentFormValue(exp, { forCopy: true });
        copySource.value = {
          experiment_id: exp.experiment_id ?? copyFrom.trim(),
          name: exp.name ?? '',
          original_description: exp.description,
        };
        message.success('已载入实验配置，请核对后创建');
      } catch {
        message.error('加载实验配置失败');
      } finally {
        pageLoading.value = false;
      }
    };

    onMounted(async () => {
      canView.value = await userCanViewEvalCenter();
      permissionLoaded.value = true;
      if (!canView.value) return;

      // copy-source overrides any restored draft (intent is clearer).
      if (route.query.copyFrom) {
        draftRestored.value = false;
        await loadCopySource();
      }

      // First-time AI tip — only when there's no copy-source flow and
      // user hasn't dismissed before.
      if (!copySource.value && !localStorage.getItem(AI_TIP_KEY) && !panelOpen.value) {
        showAiTip.value = true;
        aiTipTimer = setTimeout(() => {
          showAiTip.value = false;
        }, 10000);
      }

      setTimeout(setupObserver, 300);
    });

    // ── Draft auto-save (debounced) ──
    //
    // Refuses to write when the form is still empty + no AI dialog —
    // otherwise opening + closing the create page leaves a "phantom
    // draft" of empty fields that surfaces the recover banner on the
    // next entry. We only persist when the user has actually typed
    // something or had a real conversation with the AI.
    let draftSaveTimer: ReturnType<typeof setTimeout> | null = null;
    const saveDraftSoon = () => {
      if (draftSaveTimer) clearTimeout(draftSaveTimer);
      draftSaveTimer = setTimeout(() => {
        if (!formValueHasContent(value.value, dialogSnapshot.value)) {
          // Pristine form — nuke any stale draft and bail.
          clearDraft();
          draftAvailable.value = false;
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
          localStorage.setItem(DRAFT_KEY, JSON.stringify(d));
          draftAvailable.value = draftHasContent(d);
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
      // First open dismisses the tip permanently.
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

    const onClearDraft = () => {
      clearDraft();
      value.value = makeEmptyExperimentFormValue();
      panelOpen.value = false;
      dialogSnapshot.value = null;
      panelResetKey.value += 1;
      draftRestored.value = false;
      draftAvailable.value = false;
      message.success('草稿已清空');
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

      submitting.value = true;
      try {
        const user = await fetchCurrentUser();
        const createdBy = user?.mail?.trim();
        if (!createdBy) {
          message.warning('无法获取当前登录用户邮箱，请刷新后重试');
          return;
        }
        const body = fromExperimentFormValue(value.value);
        const payload: any = {
          name: body.name,
          description: body.description,
          datasource: body.datasource,
          sample_datasource: body.sample_datasource,
          eval_datasource: body.eval_datasource,
          created_by: createdBy,
          spec: body.spec,
        };
        const res = await LifesaverResource.createExperiment(payload);
        const st = res?.data?.status;
        if (st && st.code !== 0) {
          message.error(st.detail || '保存失败');
          return;
        }
        clearDraft();
        message.success('实验已创建');
        router.push(EXPERIMENT_LIST_PATH);
      } catch {
        message.error('保存失败，请检查网络连接');
      } finally {
        submitting.value = false;
      }
    };

    // ── Render: sidebar item (B-style: numbered circle + done check) ──
    /** Sidebar item — 4 visual states stacked from low to high priority:
     *  - pending:    gray border + numbered, inactive label
     *  - done:       light-purple chip + purple check (subtle, in-palette)
     *  - active:     filled purple + numbered + label highlighted
     *  - active+done: filled purple + white check (active beats done)
     *
     *  We dropped the previous semaphore-green `#16a34a` so the timeline
     *  reads as one cohesive purple system instead of fighting with the
     *  page-wide accent. */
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
      // active + done renders the check inside the active purple circle;
      // bare active falls back to the step number.
      const circleContent = (isActive && done) || (!isActive && done)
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
            <span style={{ fontSize: '15px', fontWeight: '600', color: v('--color-black') }}>新建实验</span>
            {draftAvailable.value && (
              <button
                style={{ marginLeft: 'auto', fontSize: '12px', color: v('--color-gray'), border: 'none', background: 'none', cursor: 'pointer', padding: '4px 8px' }}
                onClick={onClearDraft}
              >
                清空草稿
              </button>
            )}
          </div>

          {/* Banners (only render when there's something actionable —
              the previous "请仔细核对所有配置后再提交" hint was permanently
              shown, which crowded out genuine alerts like draft restore).
              Standing usage hints belong in docs / first-time onboarding,
              not as page-level banners. */}
          {draftRestored.value && (
            <div style={{ padding: '12px 28px 0' }}>
              <Alert
                type="success"
                showIcon
                banner
                style={{ borderRadius: '8px' }}
                message="已恢复未完成的草稿，可继续编辑或点右上角「清空草稿」从头开始。"
                closable
                onClose={() => { draftRestored.value = false; }}
              />
            </div>
          )}

          {/* Body: sidebar + main + (optional) AI panel.
              When the AI panel is open the timeline collapses to zero
              width so the form gets ~10% more horizontal room — AI's
              auto-scroll-to-field navigation makes the timeline mostly
              redundant in that mode. The width / opacity transition
              keeps the resize from feeling jumpy. */}
          <div style={{ flex: '1', display: 'flex', alignItems: 'flex-start', padding: '24px 28px 80px', gap: panelOpen.value ? '0' : '20px', transition: 'gap 0.25s ease' }}>
            {/* Left timeline nav */}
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

            {/* Main content */}
            <div style={{ flex: '1', minWidth: '0', display: 'flex', gap: '20px' }}>
              <div style={{ flex: '1', minWidth: '0' }}>
                <ExperimentForm
                  ref={formRef}
                  value={value.value}
                  onChange={(next: ExperimentFormValue) => { value.value = next; }}
                  submitMode="create"
                  aiPanelOpen={panelOpen.value}
                />
              </div>
              {panelOpen.value && (
                <div style={{
                  flex: '0 0 38%',
                  minWidth: '360px',
                  maxWidth: '480px',
                  position: 'sticky',
                  /* The previous height of ``calc(100vh - 140px)`` left
                     the ChatInput row below the fold on first paint —
                     the panel's natural starting position is roughly
                     viewport y=140px (max-layout chrome 64 + sticky
                     top-bar ~52 + body padding 24 = 140), and the
                     fixed bottom action bar occupies the last ~60px,
                     so the *visible* window for the panel is roughly
                     100vh - 200px. We keep ``top: 72px`` so once the
                     user scrolls past the top bar the sticky pin still
                     leaves a comfortable gap. */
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
                    key={`experiment-harness-create-${panelResetKey.value}`}
                    mode="generate"
                    snapshot={value.value as unknown as Record<string, any>}
                    copySource={copySource.value}
                    initialDialogSnapshot={dialogSnapshot.value}
                    onPatchApply={onPatchApply}
                    onClose={onPanelClose}
                    onDialogSnapshotChange={(snap: ExperimentDialogSnapshot) => { dialogSnapshot.value = snap; }}
                  />
                </div>
              )}
            </div>
          </div>

          {/* AI panel toggle — edge-attached "tab" form, vertically
              centered. Same shape as the preview-drawer toggle that
              ExperimentForm renders, but the preview toggle hides
              itself when this panel is open (see ``aiPanelOpen`` prop)
              so they never compete for the right edge. */}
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
          {/* First-time tip — anchored next to the AI toggle (only shown
              when panel is closed and user hasn't dismissed). */}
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
              <span>💡 试试 AI 帮你创建实验</span>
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
            <Button onClick={() => router.push(EXPERIMENT_LIST_PATH)}>取消</Button>
            <Button type="primary" loading={submitting.value} onClick={handleSubmit}>创建实验</Button>
          </div>
        </div>
      );
    };
  },
});
