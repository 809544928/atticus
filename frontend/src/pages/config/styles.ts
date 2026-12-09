import type { CSSProperties } from 'vue';

const v = (name: string) => `var(${name})`;

export const styles: Record<string, CSSProperties> = {
  /* ═══════ Page root ═══════ */
  container: {
    padding: '32px 40px 48px',
    backgroundColor: v('--color-sidebar'),
    minHeight: 'calc(100vh - 64px)',
  },

  /* ═══════ Header ═══════ */
  header: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: '28px',
  },
  headerLeft: {
    display: 'flex',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: '8px',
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

  /* ═══════ Card grid ═══════ */
  grid: {
    display: 'grid',
    gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))',
    gap: '20px',
  },

  /* ═══════ Individual card ═══════ */
  card: {
    position: 'relative',
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '22px 24px',
    cursor: 'pointer',
    border: '1px solid transparent',
    boxShadow: v('--shadow-soft'),
    transition: 'transform 0.28s cubic-bezier(.4,0,.2,1), box-shadow 0.28s cubic-bezier(.4,0,.2,1), border-color 0.2s ease',
    display: 'flex',
    flexDirection: 'column',
    minHeight: '192px',
    /* entrance animation — overridden inline per card */
    opacity: '0',
    transform: 'translateY(18px)',
  },
  /* applied via inline animation */
  cardVisible: {
    opacity: '1',
    transform: 'translateY(0)',
  },
  cardHover: {
    boxShadow: '0 8px 28px rgba(108,92,231,0.13)',
    borderColor: v('--color-primary'),
    transform: 'translateY(-3px)',
  },

  /* System card (built-in, not editable) */
  cardSystem: {
    borderColor: 'var(--color-border)',
    background: 'linear-gradient(135deg, var(--color-white) 0%, rgba(108,92,231,0.06) 100%)',
  },
  cardSystemHover: {
    boxShadow: '0 8px 28px rgba(108,92,231,0.12)',
    borderColor: v('--color-primary'),
    transform: 'translateY(-3px)',
  },
  cardAvatarSystem: {
    background: 'linear-gradient(135deg, #5b4bb5, #8b7ce8)',
  },
  tagSystem: {
    fontSize: '11px',
    lineHeight: '1',
    padding: '4px 10px',
    borderRadius: '100px',
    backgroundColor: 'rgba(91,75,181,0.12)',
    color: '#5b4bb5',
    fontWeight: '600',
    whiteSpace: 'nowrap',
    flexShrink: 0,
  },

  /* Card ─ top row */
  cardHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
    marginBottom: '10px',
  },
  cardAvatar: {
    width: '42px',
    height: '42px',
    borderRadius: v('--radius-md'),
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    color: v('--color-white'),
    fontWeight: '700',
    fontSize: '15px',
    flexShrink: '0',
    boxShadow: '0 2px 8px rgba(0,0,0,0.10)',
  },
  cardName: {
    fontSize: v('--text-lg'),
    fontWeight: '600',
    color: v('--color-black'),
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    flex: '1',
  },

  /* Card ─ description */
  cardDesc: {
    fontSize: v('--text-sm'),
    color: v('--color-gray'),
    lineHeight: '1.65',
    flex: '1',
    overflow: 'hidden',
    display: '-webkit-box',
    WebkitLineClamp: '2',
    WebkitBoxOrient: 'vertical',
  },

  /* Card ─ capability tags */
  cardTags: {
    display: 'flex',
    flexWrap: 'wrap',
    gap: '6px',
    marginTop: '12px',
  },
  tag: {
    fontSize: '11px',
    lineHeight: '1',
    padding: '4px 10px',
    borderRadius: '100px',
    backgroundColor: v('--color-primary-light'),
    color: v('--color-primary'),
    fontWeight: '500',
    whiteSpace: 'nowrap',
  },

  /* Card ─ footer */
  cardFooter: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginTop: '14px',
    paddingTop: '12px',
    borderTop: `1px solid ${v('--color-border')}`,
  },
  cardMeta: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    fontSize: '12px',
    color: v('--color-gray'),
    lineHeight: '1.5',
    overflow: 'hidden',
  },
  cardMetaRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
    overflow: 'hidden',
    whiteSpace: 'nowrap',
    textOverflow: 'ellipsis',
  },
  metaLabel: {
    color: v('--color-gray'),
    opacity: '0.7',
    flexShrink: '0',
  },

  /* Card ─ action buttons */
  cardActions: {
    display: 'flex',
    gap: '2px',
    flexShrink: '0',
    opacity: '0',
    transition: 'opacity 0.15s ease',
  },
  cardActionsVisible: {
    opacity: '1',
  },
  actionBtn: {
    width: '30px',
    height: '30px',
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    borderRadius: v('--radius-sm'),
    color: v('--color-gray'),
    cursor: 'pointer',
    transition: 'background 0.15s ease, color 0.15s ease',
    border: 'none',
    backgroundColor: 'transparent',
    padding: '0',
    fontSize: '14px',
  },

  /* ═══════ "Add" card ═══════ */
  addCard: {
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    border: `2px dashed ${v('--color-border')}`,
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '10px',
    cursor: 'pointer',
    minHeight: '192px',
    transition: 'all 0.25s cubic-bezier(.4,0,.2,1)',
    color: v('--color-gray'),
  },
  addCardHover: {
    borderColor: v('--color-primary'),
    color: v('--color-primary'),
    backgroundColor: v('--color-primary-light'),
    transform: 'scale(1.01)',
  },
  addCardIcon: {
    fontSize: '28px',
  },
  addCardText: {
    fontSize: v('--text-sm'),
    fontWeight: '500',
  },

  /* ═══════ Skeleton card (loading) ═══════ */
  skeletonCard: {
    backgroundColor: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '22px 24px',
    minHeight: '192px',
    display: 'flex',
    flexDirection: 'column',
    gap: '14px',
  },
  skeletonRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
  },
  skeletonCircle: {
    width: '42px',
    height: '42px',
    borderRadius: v('--radius-md'),
    backgroundColor: v('--color-off-white'),
  },
  skeletonLine: {
    height: '14px',
    borderRadius: '6px',
    backgroundColor: v('--color-off-white'),
  },

  /* ═══════ Empty state ═══════ */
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

  /* ═══════ Pagination bar ═══════ */
  paginationBar: {
    display: 'flex',
    justifyContent: 'center',
    marginTop: '32px',
  },

  /* ═══════ Detail drawer ═══════ */
  drawerSection: {
    marginBottom: '24px',
  },
  drawerSectionTitle: {
    fontSize: '13px',
    fontWeight: '600',
    color: '#1D1D1F',
    marginBottom: '14px',
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
  },
  drawerSectionIcon: {
    fontSize: '15px',
    color: '#8A8A8E',
  },
  drawerCard: {
    backgroundColor: '#FAFAFC',
    borderRadius: '12px',
    padding: '16px 18px',
    border: '1px solid #EEEEF2',
  },
  drawerRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    padding: '10px 0',
    borderBottom: '1px solid #F0F0F4',
  },
  drawerRowLast: {
    borderBottom: 'none',
    paddingBottom: 0,
  },
  drawerRowFirst: {
    paddingTop: 0,
  },
  drawerLabel: {
    fontSize: '13px',
    color: '#8A8A8E',
    fontWeight: '500',
    flexShrink: 0,
    minWidth: '80px',
  },
  drawerValue: {
    fontSize: '14px',
    color: '#1D1D1F',
    lineHeight: 1.5,
    wordBreak: 'break-word' as const,
    textAlign: 'right' as const,
    flex: 1,
  },
  drawerCode: {
    fontSize: '12px',
    fontFamily: 'var(--font-mono)',
    backgroundColor: '#F5F5F7',
    padding: '10px 14px',
    borderRadius: '8px',
    wordBreak: 'break-all' as const,
    color: '#2C2C2E',
    border: '1px solid #E5E5EA',
    marginTop: '8px',
  },
  drawerPre: {
    whiteSpace: 'pre-wrap' as const,
    wordBreak: 'break-word' as const,
    fontSize: '13px',
    lineHeight: 1.7,
    margin: 0,
    maxHeight: '180px',
    overflow: 'auto' as const,
    backgroundColor: '#F8F8FA',
    padding: '14px 16px',
    borderRadius: '10px',
    border: '1px solid #EEEEF2',
    color: '#3D3D3F',
  },
  drawerStatRow: {
    display: 'flex',
    gap: '12px',
    marginBottom: '16px',
  },
  drawerStatCard: {
    flex: 1,
    backgroundColor: '#F5F5F7',
    borderRadius: '12px',
    padding: '16px',
    textAlign: 'center' as const,
    border: '1px solid #E8E8EC',
  },
  drawerStatNumber: {
    fontSize: '28px',
    fontWeight: '700',
    color: '#1D1D1F',
    lineHeight: 1.2,
  },
  drawerStatLabel: {
    fontSize: '12px',
    color: '#8A8A8E',
    marginTop: '6px',
    fontWeight: '500',
  },
  drawerTagList: {
    display: 'flex',
    flexWrap: 'wrap' as const,
    gap: '8px',
    marginTop: '10px',
  },
  drawerTag: {
    fontSize: '12px',
    padding: '5px 12px',
    borderRadius: '16px',
    backgroundColor: '#F0F0F2',
    color: '#3D3D3F',
    fontWeight: '500',
    border: '1px solid #E5E5EA',
  },
};
