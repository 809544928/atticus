import { defineComponent, type PropType } from 'vue';

import {
  RUN_STATUS_COLORS,
  SEMANTIC_CHIP_STYLE,
  styles,
  type SemanticChipKind,
} from '../styles';

/**
 * Pill-shape chip aligned with the SF System Colors palette used by
 * the rest of atticus. Replaces ad-hoc usages of ant-design-vue
 * ``<Tag color="success">`` etc. that look out-of-place against the
 * project's apple-style design.
 *
 * Two modes:
 *   - ``status``: pass a Run status string ('running' / 'completed' / ...)
 *     and the component picks both color and Chinese label.
 *   - ``kind``: pass a semantic kind ('success' / 'error' / ...) and
 *     render arbitrary children inside the pill.
 */
export default defineComponent({
  name: 'StatusChip',
  props: {
    status: { type: String, default: '' },
    kind: { type: String as PropType<SemanticChipKind>, default: undefined },
    /** Override or supplement the auto-resolved label. Useful when
     * decorating a status with extra context like " · evaluate". */
    suffix: { type: String, default: '' },
  },
  setup(props, { slots }) {
    return () => {
      let bg: string;
      let fg: string;
      let label: string;
      if (props.status) {
        const meta = RUN_STATUS_COLORS[props.status]
          ?? { bg: SEMANTIC_CHIP_STYLE.neutral.background, fg: SEMANTIC_CHIP_STYLE.neutral.color, label: props.status };
        bg = meta.bg;
        fg = meta.fg;
        label = meta.label;
      } else if (props.kind) {
        const meta = SEMANTIC_CHIP_STYLE[props.kind] ?? SEMANTIC_CHIP_STYLE.neutral;
        bg = meta.background;
        fg = meta.color;
        label = '';
      } else {
        const meta = SEMANTIC_CHIP_STYLE.neutral;
        bg = meta.background;
        fg = meta.color;
        label = '';
      }

      return (
        <span
          style={{
            ...styles.statusChip,
            background: bg,
            color: fg,
          }}
        >
          {slots.default?.() ?? `${label}${props.suffix}`}
        </span>
      );
    };
  },
});
