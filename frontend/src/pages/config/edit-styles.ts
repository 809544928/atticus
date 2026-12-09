import type { CSSProperties } from 'vue';

const v = (name: string) => `var(${name})`;

export const editStyles: Record<string, CSSProperties> = {
  /* ═══════ Page root ═══════ */
  page: {
    height: 'calc(100vh - 64px)',
    backgroundColor: '#fafafa',
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
  },

  /* ═══════ Top bar ═══════ */
  topBar: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
    padding: '14px 32px',
    backgroundColor: 'rgba(255,255,255,0.88)',
    backdropFilter: 'blur(12px)',
    WebkitBackdropFilter: 'blur(12px)',
    borderBottom: `1px solid ${v('--color-border')}`,
    flexShrink: '0',
  },
  topBarActions: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '10px',
    marginLeft: 'auto',
  },
  backBtn: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '6px',
    fontSize: v('--text-sm'),
    color: v('--color-gray'),
    cursor: 'pointer',
    border: 'none',
    background: 'none',
    padding: '4px 8px',
    borderRadius: v('--radius-sm'),
    transition: 'color 0.15s ease, background 0.15s ease',
  },
  pageTitle: {
    fontSize: v('--text-xl'),
    fontWeight: '600',
    color: v('--color-black'),
  },

  /* ═══════ Body: left scrollable form + drag handle + right chat ═══════ */
  body: {
    flex: '1',
    display: 'flex',
    alignItems: 'stretch',
    minHeight: '0',
    overflow: 'hidden',
  },

  /* ── Left: scrollable form container ── */
  leftPanel: {
    flex: '1',
    minWidth: '0',
    overflowY: 'auto',
    padding: '24px',
  },

  /* ── Content area ── */
  main: {
    display: 'flex',
    flexDirection: 'column',
    gap: '24px',
  },

  /* ── Drag handle between panels ── */
  dragHandle: {
    width: '5px',
    cursor: 'col-resize',
    backgroundColor: '#f0f0f0',
    transition: 'background-color 0.15s',
    flexShrink: '0',
  },

  /* ── Right: harness panel wrapper (width controlled inline) ── */
  rightPanelWrap: {
    display: 'flex',
    flexDirection: 'column',
    backgroundColor: '#fff',
    overflow: 'hidden',
    flexShrink: '0',
  },

  /* ═══════ Section card ═══════ */
  sectionCard: {
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '28px 32px',
    boxShadow: v('--shadow-soft'),
  },
  sectionHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '14px',
    marginBottom: '22px',
  },
  sectionIcon: {
    width: '36px',
    height: '36px',
    borderRadius: '8px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '16px',
    flexShrink: '0',
  },
  sectionTitle: {
    fontSize: v('--text-lg'),
    fontWeight: '600',
    color: v('--color-black'),
  },
  sectionDesc: {
    fontSize: '13px',
    color: v('--color-gray'),
    marginTop: '2px',
  },

  /* ═══════ Field group ═══════ */
  fieldRow: {
    display: 'grid',
    gridTemplateColumns: '1fr 1fr',
    gap: '20px',
  },
  fieldGroup: {
    marginBottom: '20px',
  },
  fieldLabel: {
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
    fontSize: v('--text-sm'),
    fontWeight: '500',
    color: v('--color-black'),
    marginBottom: '6px',
  },
  required: {
    color: v('--color-error'),
    marginLeft: '2px',
  },
  fieldHint: {
    fontSize: '12px',
    lineHeight: '1.5',
    color: '#aaa',
    marginTop: '6px',
  },

  /* ═══════ Capability cards (data source / MCP) ═══════ */
  capabilityGrid: {
    display: 'grid',
    gridTemplateColumns: '1fr 1fr',
    gap: '16px',
  },
  capabilityCard: {
    padding: '20px 24px',
    backgroundColor: v('--color-off-white'),
    borderRadius: v('--radius-md'),
    border: `1px dashed ${v('--color-border')}`,
    display: 'flex',
    alignItems: 'center',
    gap: '14px',
    transition: 'border-color 0.15s ease',
  },
  capabilityIcon: {
    width: '40px',
    height: '40px',
    borderRadius: v('--radius-sm'),
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '18px',
    flexShrink: '0',
  },
  capabilityInfo: {
    display: 'flex',
    flexDirection: 'column',
    gap: '3px',
    flex: '1',
  },
  capabilityLabel: {
    fontSize: v('--text-sm'),
    fontWeight: '600',
    color: v('--color-black'),
  },
  capabilityValue: {
    fontSize: '12px',
    color: v('--color-gray'),
  },
  capabilityBadge: {
    fontSize: '12px',
    fontWeight: '600',
    padding: '2px 10px',
    borderRadius: '100px',
    flexShrink: '0',
  },

  /* ═══════ Data source editor (tree + detail) ═══════ */

  dsLayout: {
    display: 'flex',
    minHeight: '400px',
    border: '1px solid #e8e8e8',
    borderRadius: '8px',
    overflow: 'hidden',
  },

  /* ── Tree panel (left) ── */
  treePanel: {
    width: '272px',
    flexShrink: '0',
    backgroundColor: '#f8f9fb',
    borderRight: '1px solid #e8e8e8',
    display: 'flex',
    flexDirection: 'column',
    overflow: 'auto',
  },
  treeHeader: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '10px 14px',
    borderBottom: '1px solid #e8e8e8',
    fontSize: '13px',
    fontWeight: '600',
    color: '#595959',
    userSelect: 'none',
  },
  treeHeaderAdd: {
    width: '22px',
    height: '22px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    cursor: 'pointer',
    borderRadius: '4px',
    color: '#52c41a',
    transition: 'background 0.15s',
  },
  treeBody: {
    flex: '1',
    padding: '6px 0',
    overflow: 'auto',
  },
  treeDsRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    padding: '6px 10px',
    cursor: 'pointer',
    transition: 'background 0.1s',
    userSelect: 'none',
  },
  treeTableRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    padding: '5px 10px 5px 42px',
    cursor: 'pointer',
    transition: 'background 0.1s',
    userSelect: 'none',
    fontSize: '13px',
    color: '#595959',
  },
  treeRowSelected: {
    backgroundColor: '#e6f4ff',
  },
  treeArrow: {
    width: '16px',
    height: '16px',
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '8px',
    color: '#bfbfbf',
    transition: 'transform 0.15s ease',
    flexShrink: '0',
  },
  treeArrowExpanded: {
    transform: 'rotate(90deg)',
  },
  treeDsIcon: {
    width: '16px',
    height: '16px',
    borderRadius: '3px',
    backgroundColor: '#3b82f6',
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: '0',
  },
  treeDsName: {
    fontSize: '13px',
    fontWeight: '500',
    color: '#262626',
    flex: '1',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  treeDsType: {
    fontSize: '10px',
    color: '#8c8c8c',
    backgroundColor: '#eee',
    padding: '1px 5px',
    borderRadius: '3px',
    flexShrink: '0',
  },
  treeAction: {
    width: '18px',
    height: '18px',
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    cursor: 'pointer',
    borderRadius: '3px',
    color: '#52c41a',
    flexShrink: '0',
    opacity: '0',
    transition: 'opacity 0.15s',
  },
  treeActionDel: {
    width: '18px',
    height: '18px',
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    cursor: 'pointer',
    borderRadius: '3px',
    color: '#ff4d4f',
    flexShrink: '0',
    opacity: '0',
    transition: 'opacity 0.15s',
  },
  treeTableIcon: {
    width: '10px',
    height: '10px',
    borderRadius: '2px',
    backgroundColor: '#f59e0b',
    flexShrink: '0',
  },
  treeTableName: {
    fontSize: '13px',
    flex: '1',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  treeTableCount: {
    fontSize: '10px',
    color: '#bfbfbf',
    flexShrink: '0',
  },
  treeEmpty: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    padding: '12px 14px',
    fontSize: '13px',
    color: '#52c41a',
    cursor: 'pointer',
    transition: 'background 0.1s',
  },

  /* ── Detail panel (right) ── */
  detailPanel: {
    flex: '1',
    padding: '20px 24px',
    overflow: 'auto',
    backgroundColor: '#fff',
  },
  detailTitle: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    fontSize: '15px',
    color: '#262626',
    paddingBottom: '14px',
    borderBottom: '1px solid #f0f0f0',
    marginBottom: '16px',
  },
  detailTableIcon: {
    width: '20px',
    height: '20px',
    borderRadius: '4px',
    backgroundColor: '#f59e0b',
    flexShrink: '0',
  },
  detailBreadcrumb: {
    fontSize: '12px',
    color: '#bfbfbf',
    fontWeight: '400',
  },
  detailForm: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    marginBottom: '20px',
  },
  detailFormRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
  },
  detailFormLabel: {
    width: '40px',
    flexShrink: '0',
    fontSize: '13px',
    fontWeight: '500',
    color: '#8c8c8c',
    textAlign: 'right',
  },
  detailHint: {
    textAlign: 'center',
    padding: '40px 0',
    color: '#bfbfbf',
    fontSize: '13px',
  },
  detailEmpty: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '12px',
    height: '100%',
    minHeight: '300px',
    color: '#bfbfbf',
    fontSize: '13px',
  },

  /* ── Field actions ── */
  fieldActions: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    marginBottom: '10px',
  },
  fieldCount: {
    fontSize: '13px',
    color: '#8c8c8c',
  },

  /* ── Column grid (spreadsheet) ── */
  colGrid: {
    display: 'flex',
    flexDirection: 'column',
    border: '1px solid #e8e8e8',
    borderRadius: '6px',
    overflow: 'hidden',
  },
  colGridHeader: {
    display: 'flex',
    padding: '0',
    backgroundColor: '#fafafa',
    borderBottom: '1px solid #f0f0f0',
    fontSize: '12px',
    fontWeight: '500',
    color: '#8c8c8c',
  },
  colRow: {
    display: 'flex',
    alignItems: 'center',
    padding: '0',
    fontSize: '13px',
    borderBottom: '1px solid #f5f5f5',
    minWidth: '0',
  },
  /** 字段名列：固定宽度 + minWidth:0 防止长名溢出到「类型」列 */
  colCellName: {
    flex: '0 0 180px',
    width: '180px',
    minWidth: '0',
    maxWidth: '180px',
    boxSizing: 'border-box',
    padding: '7px 12px',
    overflow: 'hidden',
  },
  colCellNameVal: {
    width: '160px',
    flexShrink: '0',
    padding: '7px 12px',
    fontFamily: "'SF Mono', 'Fira Code', 'Consolas', monospace",
    fontWeight: '500',
    color: '#262626',
    fontSize: '12px',
  },
  colCellType: {
    flex: '0 0 220px',
    width: '220px',
    minWidth: '0',
    maxWidth: '220px',
    boxSizing: 'border-box',
    padding: '7px 8px',
    overflow: 'hidden',
  },
  colCellTypeVal: {
    width: '160px',
    flexShrink: '0',
    padding: '7px 8px',
    fontSize: '12px',
    color: '#8c8c8c',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  colCellDesc: {
    flex: '1',
    minWidth: '0',
    padding: '7px 8px',
  },
  colCellAction: {
    width: '36px',
    flexShrink: '0',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
  },

  /* ═══════ Loading ═══════ */
  loadingWrap: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    padding: '120px 0',
    flex: '1',
  },
};

/**
 * 字段被 AI 写入时的高亮 CSS（用 className 而不是 inline style，因为
 * Vue 的 inline style 不支持 @keyframes）。挂到全局 <head> 中只挂一次。
 */
let _flashStyleInjected = false;
export const ensureFieldFlashStyleInjected = (): void => {
  if (_flashStyleInjected) return;
  if (typeof document === 'undefined') return;
  const style = document.createElement('style');
  style.setAttribute('data-agent-harness', 'field-flash');
  style.textContent = `
@keyframes agentHarnessFieldFlash {
  0%   { background-color: rgba(22,119,255,0.20); box-shadow: 0 0 0 4px rgba(22,119,255,0.20); }
  60%  { background-color: rgba(22,119,255,0.08); box-shadow: 0 0 0 2px rgba(22,119,255,0.10); }
  100% { background-color: transparent; box-shadow: none; }
}
.field-flash-update {
  animation: agentHarnessFieldFlash 1.2s ease-out;
  border-radius: 8px;
}
.external-skill-card:hover {
  border-color: rgba(22, 119, 255, 0.5) !important;
  box-shadow: 0 2px 8px rgba(22, 119, 255, 0.08);
}
.external-skill-card:focus-visible {
  outline: 2px solid rgba(22, 119, 255, 0.6);
  outline-offset: 2px;
}
`;
  document.head.appendChild(style);
  _flashStyleInjected = true;
};
