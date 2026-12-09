/**
 * ExpandableTextarea — drop-in replacement for AntD's ``<Input.TextArea>``
 * that adds a hover-only "expand to modal" affordance for fields whose
 * inline real estate is too small for the actual content (LLM judge
 * prompts, agent selector instructions, output_schema JSON, etc.).
 *
 * Why a separate wrapper instead of styling each TextArea inline:
 *  - 7 evaluator-form fields need the same treatment, all benefit from
 *    one place to tune the icon position / modal size / character
 *    counter.
 *  - The expand button must be hover-only so the form doesn't gain a
 *    permanent visual artifact that competes with the existing field
 *    chrome (label tooltip, "复制" buttons, etc.).
 *  - The modal lives at this layer so the parent doesn't have to manage
 *    a per-field ``expandedField`` state ref.
 *
 * Public API mirrors ``Input.TextArea`` for the props we need; users
 * pass ``v-model:value`` (or ``value`` + ``onUpdate:value``) and the
 * usual ``rows`` / ``placeholder`` / ``onChange`` / ``style``. Inline
 * edits emit immediately; modal edits are buffered locally and committed
 * on "应用".
 */
import { ExpandAltOutlined } from '@ant-design/icons-vue';
import { Input, Modal } from 'ant-design-vue';
import {
  computed,
  defineComponent,
  type CSSProperties,
  type PropType,
  ref,
  watch,
} from 'vue';

export interface ExpandableTextareaProps {
  value: string;
  rows?: number;
  placeholder?: string;
  disabled?: boolean;
  /** Style applied to the inner ``<Input.TextArea>`` (font-family,
   *  width, min-height, etc.). Wrapper styling is handled internally. */
  textareaStyle?: CSSProperties;
  /** Modal title; defaults to a generic 编辑 if omitted. */
  expandTitle?: string;
  /** Show character count under the modal textarea. */
  showCount?: boolean;
  onChange?: (e?: any) => void;
}

export default defineComponent({
  name: 'ExpandableTextarea',
  props: {
    value: { type: String, required: true },
    rows: { type: Number, default: 3 },
    placeholder: { type: String, default: '' },
    disabled: { type: Boolean, default: false },
    textareaStyle: {
      type: Object as PropType<CSSProperties>,
      default: () => ({}),
    },
    expandTitle: { type: String, default: '编辑' },
    showCount: { type: Boolean, default: true },
    onChange: {
      type: Function as PropType<(e?: any) => void>,
      default: () => {},
    },
  },
  // Declaring ``update:value`` lets callers use the Vue template DSL
  // ``v-model:value={x}`` / JSX ``onUpdate:value={fn}`` cleanly — both
  // the kebab-and-colon and the camelCase variants resolve through
  // Vue's emit-shim, no manual prop wiring needed.
  emits: ['update:value'],
  setup(props, { emit }) {
    const hovering = ref(false);
    const open = ref(false);
    /** Buffered value used while the modal is open — applied to props
     *  on "应用". Discarded on cancel / close-via-mask so accidental
     *  modal closes don't lose the user's pre-modal value either. */
    const draft = ref(props.value);

    // Whenever the modal opens, snapshot the current outside value into
    // draft. We don't want the modal's internal state to drift if the
    // outside changes while open, but in practice opening is short.
    watch(open, (v) => {
      if (v) draft.value = props.value;
    });

    const charCount = computed(() => draft.value.length);

    const handleApply = () => {
      emit('update:value', draft.value);
      // Synthesise a change event so callers using ``onChange`` to
      // trigger validation / draft persistence still fire.
      props.onChange();
      open.value = false;
    };

    const handleCancel = () => {
      open.value = false;
    };

    return () => (
      <>
        <div
          style={{ position: 'relative' }}
          onMouseenter={() => { hovering.value = true; }}
          onMouseleave={() => { hovering.value = false; }}
        >
          <Input.TextArea
            value={props.value}
            onUpdate:value={(val: string) => emit('update:value', val)}
            rows={props.rows}
            placeholder={props.placeholder}
            disabled={props.disabled}
            onChange={(e: any) => props.onChange(e)}
            style={props.textareaStyle}
          />
          {/* Expand affordance — hover-only so the textarea looks
              identical to plain ``Input.TextArea`` at rest. Top-right,
              16×16 icon with 4px breathing room from the textarea's
              own scrollbar zone. */}
          {!props.disabled && hovering.value && (
            <button
              type="button"
              onClick={() => { open.value = true; }}
              title="展开编辑"
              aria-label="展开编辑"
              style={{
                position: 'absolute',
                top: '6px',
                right: '8px',
                width: '22px',
                height: '22px',
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                background: 'rgba(255, 255, 255, 0.92)',
                border: '1px solid #ece9fa',
                borderRadius: '4px',
                cursor: 'pointer',
                color: '#6c5ce7',
                fontSize: '11px',
                padding: 0,
                boxShadow: '0 1px 3px rgba(0, 0, 0, 0.05)',
              }}
            >
              <ExpandAltOutlined />
            </button>
          )}
        </div>

        <Modal
          open={open.value}
          title={props.expandTitle}
          width={720}
          okText="应用"
          cancelText="取消"
          onOk={handleApply}
          onCancel={handleCancel}
          /** Close-via-mask click is treated as cancel — same as the
           *  cancel button. AntD calls onCancel for both. */
          maskClosable={false}
          destroyOnClose
        >
          <Input.TextArea
            value={draft.value}
            onUpdate:value={(val: string) => { draft.value = val; }}
            rows={16}
            placeholder={props.placeholder}
            style={{
              ...props.textareaStyle,
              fontSize: '13px',
              lineHeight: '1.6',
            }}
            autoFocus
          />
          {props.showCount && (
            <div
              style={{
                marginTop: '8px',
                fontSize: '11px',
                color: '#8c8c8c',
                textAlign: 'right',
              }}
            >
              {charCount.value} 字符
            </div>
          )}
        </Modal>
      </>
    );
  },
});
