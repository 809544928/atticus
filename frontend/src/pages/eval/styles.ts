import type { CSSProperties } from 'vue';

const v = (name: string) => `var(${name})`;

export const styles: Record<string, CSSProperties> = {
  container: {
    padding: '32px 40px 48px',
    backgroundColor: v('--color-sidebar'),
    minHeight: 'calc(100vh - 64px)',
  },

  header: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: '28px',
  },
  headerTitle: {
    fontSize: v('--text-2xl'),
    fontWeight: '700',
    color: v('--color-black'),
    letterSpacing: '-0.3px',
  },
  headerActions: {
    display: 'flex',
    gap: '12px',
    alignItems: 'center',
  },

  // Table 容器卡片
  tableCard: {
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '0',
    boxShadow: v('--shadow-soft'),
    overflow: 'hidden',
  },

  // 搜索/过滤栏
  filterBar: {
    display: 'flex',
    gap: '12px',
    padding: '16px 24px',
    borderBottom: '1px solid var(--color-border)',
    alignItems: 'center',
  },

  // 空态
  empty: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    padding: '80px 20px',
    color: v('--color-gray'),
    gap: '12px',
  },
  emptyIcon: {
    fontSize: '48px',
    opacity: '0.25',
  },
  emptyText: {
    fontSize: v('--text-base'),
  },

  // Kind Tag 颜色
  tagRule: {
    color: '#389e0d',
    backgroundColor: '#f6ffed',
    borderColor: '#b7eb8f',
  },
  tagLlmJudge: {
    color: '#6C5CE7',
    backgroundColor: 'rgba(108,92,231,0.08)',
    borderColor: 'rgba(108,92,231,0.3)',
  },
  tagHuman: {
    color: '#096dd9',
    backgroundColor: '#e6f7ff',
    borderColor: '#91d5ff',
  },

  // Steps 表单容器
  formContainer: {
    maxWidth: '900px',
    margin: '0 auto',
  },
  formCard: {
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '32px',
    boxShadow: v('--shadow-soft'),
    marginBottom: '24px',
  },
  formSectionTitle: {
    fontSize: '15px',
    fontWeight: '600',
    color: v('--color-black'),
    marginBottom: '20px',
    paddingBottom: '12px',
    borderBottom: '1px solid var(--color-border)',
  },

  // 底部操作栏
  footerBar: {
    position: 'fixed',
    bottom: '0',
    left: '0',
    right: '0',
    backgroundColor: v('--color-white'),
    borderTop: '1px solid var(--color-border)',
    padding: '12px 40px',
    display: 'flex',
    justifyContent: 'flex-end',
    gap: '12px',
    zIndex: '100',
  },

  // 面包屑
  breadcrumb: {
    marginBottom: '20px',
  },

  // Evaluator 小卡片（已选列表）
  evalCard: {
    display: 'inline-flex',
    flexDirection: 'column',
    gap: '4px',
    padding: '12px 16px',
    backgroundColor: '#FAFAFC',
    borderRadius: '10px',
    border: '1px solid #EEEEF2',
    position: 'relative',
    minWidth: '180px',
    transition: 'border-color 0.2s ease',
  },
  evalCardHover: {
    borderColor: v('--color-primary'),
  },
  evalCardName: {
    fontSize: '14px',
    fontWeight: '600',
    color: v('--color-black'),
  },
  evalCardMeta: {
    fontSize: '12px',
    color: v('--color-gray'),
  },
  evalCardRemove: {
    position: 'absolute',
    top: '6px',
    right: '6px',
    cursor: 'pointer',
    color: v('--color-gray'),
    fontSize: '12px',
    opacity: '0.6',
    transition: 'opacity 0.15s ease',
  },

  // 详情页信息卡片
  detailCard: {
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '24px',
    boxShadow: v('--shadow-soft'),
    marginBottom: '20px',
  },
  detailTitle: {
    fontSize: '20px',
    fontWeight: '700',
    color: v('--color-black'),
    marginBottom: '6px',
  },
  detailDesc: {
    fontSize: '14px',
    color: v('--color-gray'),
    lineHeight: '1.6',
    marginBottom: '16px',
  },
  detailMeta: {
    display: 'flex',
    gap: '24px',
    fontSize: '13px',
    color: v('--color-gray'),
  },
  detailMetaItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
  },
  detailSectionTitle: {
    fontSize: '15px',
    fontWeight: '600',
    color: v('--color-black'),
    marginBottom: '16px',
  },

  // 详情 evaluator 卡片
  detailEvalCard: {
    backgroundColor: '#FAFAFC',
    borderRadius: '12px',
    padding: '16px 20px',
    border: '1px solid #EEEEF2',
    marginBottom: '12px',
  },
  detailEvalName: {
    fontSize: '15px',
    fontWeight: '600',
    color: v('--color-black'),
    marginBottom: '8px',
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
  },
  detailEvalRow: {
    display: 'flex',
    gap: '24px',
    fontSize: '13px',
    color: '#636366',
    marginBottom: '4px',
  },
  detailEvalLabel: {
    color: '#8A8A8E',
    minWidth: '60px',
  },

  // ── Run-detail / dashboard shared styles ──
  // The pages added in the eval-frontend-runs batch (实验主页 dashboard,
  // Run 列表, Run 详情, Result/Report/Samples Tabs) use these as the
  // canonical look so they match the apple-style design system used
  // across the rest of atticus.

  /** Page-level container — soft gray background, generous padding,
   * matches ``styles.container`` but bounded for centered content. */
  pageContainer: {
    padding: '32px 40px 48px',
    backgroundColor: v('--color-sidebar'),
    minHeight: 'calc(100vh - 64px)',
  },
  pageContent: {
    maxWidth: '1280px',
    margin: '0 auto',
  },
  pageBreadcrumb: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
    marginBottom: '16px',
    fontSize: v('--text-sm'),
    color: v('--color-gray'),
  },
  pageHeading: {
    fontSize: v('--text-xl'),
    fontWeight: '700',
    color: v('--color-black'),
    letterSpacing: '-0.2px',
    margin: '0',
  },
  pageMeta: {
    fontSize: v('--text-sm'),
    color: v('--color-gray'),
    marginTop: '4px',
  },

  /** Soft-shadow card (no border) — the default surface for our content.
   * Wraps a section's body. */
  surfaceCard: {
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '20px 24px',
    boxShadow: v('--shadow-soft'),
    marginBottom: '16px',
  },
  surfaceCardCompact: {
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '14px 18px',
    boxShadow: v('--shadow-soft'),
    marginBottom: '12px',
  },
  surfaceSectionTitle: {
    fontSize: v('--text-base'),
    fontWeight: '600',
    color: v('--color-black'),
    margin: '0 0 12px',
  },

  /** Inset card — for nested cards (e.g. evaluator card inside a section).
   * Slight gray background, no shadow. */
  insetCard: {
    backgroundColor: '#FAFAFC',
    borderRadius: v('--radius-md'),
    padding: '12px 14px',
    border: '1px solid #EEEEF2',
  },

  /** Pill-shape status chip used by RunStatusChip. The colors are
   * applied per-status by the helper below. */
  statusChip: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '4px',
    padding: '3px 10px',
    borderRadius: '999px',
    fontSize: v('--text-xs'),
    fontWeight: '500',
    lineHeight: '1.4',
    // Without ``nowrap`` Chinese labels longer than 3 chars (eg. "等待
    // 人审") wrap inside the chip when the column is narrow, doubling
    // its height. ``nowrap`` forces a single-line pill shape.
    whiteSpace: 'nowrap',
  },

  /** Quick-filter chip — used in lists and Samples tab. */
  filterChip: {
    padding: '4px 12px',
    borderRadius: '999px',
    fontSize: v('--text-xs'),
    cursor: 'pointer',
    border: '1px solid transparent',
    transition: 'background 0.15s, border-color 0.15s',
    userSelect: 'none' as const,
  },
};

/**
 * Color tokens for run status pills. Use ``getRunStatusStyle(status)``
 * from utilities to get ``{background, color}`` you can spread onto
 * ``styles.statusChip``. Keeps Ant Design's default palette out of the
 * UI so we stay on the SF System Colors used by the rest of atticus.
 */
export const RUN_STATUS_COLORS: Record<string, { bg: string; fg: string; label: string }> = {
  pending:        { bg: 'rgba(142,142,147,0.12)', fg: '#636366', label: '排队中' },
  running:        { bg: 'rgba(0,122,255,0.12)',   fg: '#0067D6', label: '运行中' },
  waiting_review: { bg: 'rgba(255,149,0,0.14)',   fg: '#C26900', label: '等待人审' },
  cancelling:     { bg: 'rgba(255,149,0,0.14)',   fg: '#C26900', label: '取消中' },
  cancelled:      { bg: 'rgba(142,142,147,0.12)', fg: '#636366', label: '已取消' },
  completed:      { bg: 'rgba(52,199,89,0.14)',   fg: '#1C8C3A', label: '已完成' },
  failed:         { bg: 'rgba(255,59,48,0.12)',   fg: '#C91D1D', label: '失败' },
};

/** Evaluator-kind chip colors. Mirrors ``styles.tagRule`` /
 * ``styles.tagLlmJudge`` / ``styles.tagHuman`` shape so we can reuse
 * those CSSProperties directly via ant-design-vue's ``style`` prop. */
export const EVALUATOR_KIND_TAG_STYLE: Record<string, { background: string; color: string; border: string }> = {
  rule:      { background: 'rgba(52,199,89,0.10)',   color: '#1C8C3A', border: '1px solid rgba(52,199,89,0.24)' },
  llm_judge: { background: 'rgba(108,92,231,0.10)',  color: '#6C5CE7', border: '1px solid rgba(108,92,231,0.24)' },
  human:     { background: 'rgba(0,122,255,0.10)',   color: '#0067D6', border: '1px solid rgba(0,122,255,0.24)' },
};

/** Generic semantic chip styles for "ok / warning / error / neutral".
 * Use these for "已完成 / 失败 / 不一致" Tag-like elements where
 * you'd otherwise reach for ``color="success"`` etc. */
export const SEMANTIC_CHIP_STYLE = {
  success: { background: 'rgba(52,199,89,0.12)',   color: '#1C8C3A' },
  error:   { background: 'rgba(255,59,48,0.12)',   color: '#C91D1D' },
  warning: { background: 'rgba(255,149,0,0.14)',   color: '#C26900' },
  info:    { background: 'rgba(0,122,255,0.12)',   color: '#0067D6' },
  primary: { background: 'rgba(108,92,231,0.10)',  color: '#6C5CE7' },
  neutral: { background: 'rgba(142,142,147,0.12)', color: '#636366' },
} as const;

export type SemanticChipKind = keyof typeof SEMANTIC_CHIP_STYLE;
