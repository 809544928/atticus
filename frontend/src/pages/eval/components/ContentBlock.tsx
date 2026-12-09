/**
 * ContentBlock — collapsible card for "input / output / metadata"
 * style content with optional Markdown rendering.
 *
 * Extracted from ``RecordViewer.tsx`` so both:
 *   - ``RecordViewer`` (used by ReviewDrawer)
 *   - ``SampleDrawer`` (Run-detail Samples tab)
 *
 * share the same visual treatment for the input/output panes. Keeping
 * one renderer means human-review and "what did the evaluator see"
 * always look identical — same Markdown table styling, same code
 * block treatment, same fold behavior.
 *
 * Why not just import RecordViewer wholesale into SampleDrawer:
 * SampleDrawer needs to surface per-judgment metadata (selector kind,
 * agent reasoning, model used) that RecordViewer doesn't model. Sharing
 * the leaf component keeps the visual consistency without forcing the
 * outer panels to merge.
 */
import {
  CodeOutlined,
  DatabaseOutlined,
  DownOutlined,
  FileTextOutlined,
  ImportOutlined,
  RightOutlined,
} from '@ant-design/icons-vue';
import { Marked } from 'marked';
import { computed, defineComponent, ref, type PropType } from 'vue';

const marked = new Marked({ breaks: true, gfm: true });

const MD_STYLE_ID = 'content-block-md-style';
if (typeof document !== 'undefined' && !document.getElementById(MD_STYLE_ID)) {
  const style = document.createElement('style');
  style.id = MD_STYLE_ID;
  // Scoped via ``.content-block-md`` so it never bleeds onto other
  // pages' markdown (the eval report has its own renderer with
  // intentionally larger headings).
  style.textContent = `
.content-block-md {
  font-size: 13px;
  line-height: 1.7;
  color: #333;
  word-break: break-word;
  overflow-wrap: break-word;
}
.content-block-md h1,
.content-block-md h2,
.content-block-md h3,
.content-block-md h4,
.content-block-md h5,
.content-block-md h6 {
  font-size: 14px;
  font-weight: 600;
  margin: 10px 0 4px;
  line-height: 1.5;
}
.content-block-md h1 { font-size: 15px; }
.content-block-md p { margin: 4px 0; }
.content-block-md ul, .content-block-md ol {
  margin: 4px 0;
  padding-left: 1.4em;
}
.content-block-md li { margin: 2px 0; }
.content-block-md li::marker { color: #999; }
.content-block-md code {
  font-size: 12px;
  background: rgba(0,0,0,0.04);
  padding: 1px 4px;
  border-radius: 3px;
}
.content-block-md pre {
  font-size: 12px;
  background: #f6f6f9;
  padding: 8px 12px;
  border-radius: 6px;
  overflow-x: auto;
  margin: 6px 0;
}
.content-block-md blockquote {
  margin: 6px 0;
  padding: 4px 12px;
  border-left: 3px solid #ddd;
  color: #666;
}
.content-block-md table {
  border-collapse: collapse;
  font-size: 12px;
  margin: 6px 0;
}
.content-block-md th, .content-block-md td {
  border: 1px solid #e8e8e8;
  padding: 4px 8px;
}
.content-block-md img { max-width: 100%; border-radius: 4px; }
.content-block-md hr { border: none; border-top: 1px solid #eee; margin: 8px 0; }
`;
  document.head.appendChild(style);
}

function renderMd(md: string): string {
  const html = marked.parse(md);
  return typeof html === 'string' ? html : '';
}

/** A value is "plain text" (vs. JSON-like) when it's a string that
 * does not parse as JSON. Markdown rendering is gated on this so we
 * don't accidentally render a serialized object as Markdown. */
function isPlainText(val: unknown): val is string {
  if (typeof val !== 'string') return false;
  try { JSON.parse(val); return false; } catch { return true; }
}

function formatJson(val: unknown): string {
  if (val == null) return '—';
  if (typeof val === 'string') {
    try { return JSON.stringify(JSON.parse(val), null, 2); } catch { return val; }
  }
  if (typeof val === 'object') return JSON.stringify(val, null, 2);
  return String(val);
}

/** Visual theme — accent color + icon. Decoupled from ``label`` so
 * callers can use localized labels (e.g. "输入") while still picking
 * the Input/Output accent palette. */
type Theme = 'input' | 'output' | 'metadata' | 'default';

const THEME_BY_KEY: Record<Theme, { accent: string; bg: string; icon: any }> = {
  input: { accent: '#1890ff', bg: 'rgba(24,144,255,0.03)', icon: ImportOutlined },
  output: { accent: '#52c41a', bg: 'rgba(82,196,26,0.03)', icon: FileTextOutlined },
  metadata: { accent: '#8c8c8c', bg: 'rgba(0,0,0,0.015)', icon: DatabaseOutlined },
  default: { accent: '#595959', bg: 'rgba(0,0,0,0.01)', icon: CodeOutlined },
};

// Legacy lookup so existing RecordViewer call sites that pass English
// labels (``Input`` / ``Output`` / ``Metadata``) keep working without
// having to specify ``theme`` explicitly.
const THEME_BY_LABEL: Record<string, Theme> = {
  Input: 'input',
  Output: 'output',
  Metadata: 'metadata',
};

export default defineComponent({
  name: 'ContentBlock',
  props: {
    label: { type: String, required: true },
    content: { type: [String, Number, Object, Array, Boolean, null] as PropType<any>, default: null },
    path: { type: String, default: '' },
    defaultOpen: { type: Boolean, default: true },
    markdown: { type: Boolean, default: false },
    /** Visual accent. When omitted, derived from ``label`` (back-compat
     * with the old hard-coded English labels). */
    theme: { type: String as PropType<Theme>, default: undefined },
  },
  setup(props) {
    const open = ref(props.defaultOpen);

    const htmlContent = computed(() => {
      if (!props.markdown || !isPlainText(props.content)) return null;
      return renderMd(props.content);
    });

    return () => {
      const themeKey: Theme = props.theme
        ?? THEME_BY_LABEL[props.label]
        ?? 'default';
      const theme = THEME_BY_KEY[themeKey];
      const Icon = theme.icon;

      return (
        <div
          class="rounded-lg overflow-hidden"
          style={{ border: `1px solid ${open.value ? theme.accent + '30' : '#e8e8e8'}` }}
        >
          {/* Header with colored left accent */}
          <div
            class="flex items-center gap-2 px-3.5 py-2 cursor-pointer select-none transition-colors"
            style={{
              backgroundColor: open.value ? theme.bg : 'rgba(0,0,0,0.01)',
              borderLeft: `3px solid ${theme.accent}`,
            }}
            onClick={() => { open.value = !open.value; }}
          >
            <Icon style={{ fontSize: '13px', color: theme.accent }} />
            <span
              class="text-xs font-bold uppercase tracking-wider"
              style={{ color: theme.accent }}
            >
              {props.label}
            </span>
            {props.path && (
              <code class="text-xs text-gray-400 ml-auto font-normal tabular-nums">{props.path}</code>
            )}
            <span class="ml-auto text-gray-400 text-xs" style={{ marginLeft: props.path ? '8px' : 'auto' }}>
              {open.value ? <DownOutlined /> : <RightOutlined />}
            </span>
          </div>

          {/* Body */}
          {open.value && (
            <div
              class="px-4 py-3"
              style={{ borderLeft: `3px solid ${theme.accent}20`, borderTop: `1px solid ${theme.accent}15` }}
            >
              {htmlContent.value
                ? <div class="content-block-md" innerHTML={htmlContent.value} />
                : (
                  <pre class="whitespace-pre-wrap text-sm text-gray-800 font-mono m-0 leading-relaxed break-words">
                    {formatJson(props.content)}
                  </pre>
                )
              }
            </div>
          )}
        </div>
      );
    };
  },
});
