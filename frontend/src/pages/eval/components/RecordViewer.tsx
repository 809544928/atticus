import { defineComponent, type PropType } from 'vue';

import ContentBlock from './ContentBlock';

interface SelectedContent {
  role: string;
  value: any;
  path?: string;
}

const META_SKIP_KEYS = new Set([
  'record_id', 'source', 'kind', 'start_time', 'end_time', 'tags', 'traces', 'report',
]);

export default defineComponent({
  name: 'RecordViewer',
  props: {
    selectedInput: { type: Object as PropType<SelectedContent | null>, default: null },
    selectedOutput: { type: Object as PropType<SelectedContent | null>, default: null },
    recordData: { type: Object as PropType<Record<string, any>>, default: () => ({}) },
    context: { type: Object as PropType<Record<string, any>>, default: () => ({}) },
  },
  setup(props) {
    return () => {
      const hasSelected = props.selectedInput || props.selectedOutput;
      const rd = props.recordData;

      const metadataEntries = Object.entries(rd.metadata ?? {});
      const extraEntries = Object.entries(rd).filter(
        ([k]) => !META_SKIP_KEYS.has(k) && k !== 'input' && k !== 'output' && k !== 'metadata',
      );

      const ctx = props.context;

      return (
        <div class="space-y-3 h-full">
          {/* IDs bar */}
          {(ctx.sample_id || ctx.record_id) && (
            <div
              class="flex items-center gap-3 px-3 py-1.5 rounded-md text-xs"
              style={{ backgroundColor: 'rgba(0,0,0,0.025)' }}
            >
              {ctx.sample_id && (
                <span class="text-gray-400">
                  Sample <code class="text-gray-600 ml-0.5">{ctx.sample_id}</code>
                </span>
              )}
              {ctx.sample_id && ctx.record_id && <span class="text-gray-300">|</span>}
              {ctx.record_id && (
                <span class="text-gray-400">
                  Record <code class="text-gray-600 ml-0.5">{ctx.record_id}</code>
                </span>
              )}
            </div>
          )}

          {hasSelected ? (
            <>
              {props.selectedInput && (
                <ContentBlock
                  label="Input"
                  content={props.selectedInput.value}
                  path={props.selectedInput.path}
                  markdown
                />
              )}
              {props.selectedOutput && (
                <ContentBlock
                  label="Output"
                  content={props.selectedOutput.value}
                  path={props.selectedOutput.path}
                  markdown
                />
              )}

              {metadataEntries.length > 0 && (
                <ContentBlock
                  label="Metadata"
                  content={rd.metadata}
                  defaultOpen={false}
                />
              )}
            </>
          ) : (
            <>
              {rd.input != null && (
                <ContentBlock label="Input" content={rd.input} markdown />
              )}
              {rd.output != null && (
                <ContentBlock label="Output" content={rd.output} markdown />
              )}

              {metadataEntries.length > 0 && (
                <ContentBlock
                  label="Metadata"
                  content={rd.metadata}
                  defaultOpen={rd.input == null && rd.output == null}
                />
              )}

              {extraEntries.map(([key, val]) => (
                <ContentBlock
                  key={key}
                  label={key}
                  content={val}
                  defaultOpen={false}
                />
              ))}

              {Object.keys(rd).length === 0 && (
                <div class="text-sm text-gray-400 py-8 text-center">暂无 Record 数据</div>
              )}
            </>
          )}
        </div>
      );
    };
  },
});
