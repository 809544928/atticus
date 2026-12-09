import { InputNumber, Select } from 'ant-design-vue';
import { computed, defineComponent, type PropType } from 'vue';

export interface ScoreSchema {
  name: string;
  data_type: string;
  categories?: string[];
  min_value?: number;
  max_value?: number;
}

export default defineComponent({
  name: 'ScoreInput',
  props: {
    schema: { type: Object as PropType<ScoreSchema>, required: true },
    value: { type: [String, Number, Boolean, null] as PropType<string | number | boolean | null>, default: null },
    disabled: { type: Boolean, default: false },
  },
  emits: ['update:value'],
  setup(props, { emit }) {
    const update = (v: any) => emit('update:value', v);

    const boolOptions = [
      { value: 'pass', label: 'Pass' },
      { value: 'fail', label: 'Fail' },
    ];

    const categoryOptions = computed(() =>
      (props.schema.categories ?? []).map(c => ({ value: c, label: c })),
    );

    return () => {
      const dt = props.schema.data_type;

      if (dt === 'boolean') {
        return (
          <Select
            value={props.value as string}
            options={boolOptions}
            placeholder="选择评分"
            disabled={props.disabled}
            onChange={update}
            class="w-full"
          />
        );
      }

      if (dt === 'categorical') {
        return (
          <Select
            value={props.value as string}
            options={categoryOptions.value}
            placeholder="选择分类"
            disabled={props.disabled}
            onChange={update}
            class="w-full"
          />
        );
      }

      if (dt === 'numeric') {
        return (
          <InputNumber
            value={props.value as number}
            min={props.schema.min_value}
            max={props.schema.max_value}
            disabled={props.disabled}
            onChange={update}
            class="w-full"
          />
        );
      }

      return (
        <Select
          value={props.value as string}
          options={boolOptions}
          placeholder="选择评分"
          disabled={props.disabled}
          onChange={update}
          class="w-full"
        />
      );
    };
  },
});
