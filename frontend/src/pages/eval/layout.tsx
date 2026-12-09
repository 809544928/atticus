import { defineComponent } from 'vue';
import { RouterView } from 'vue-router';

export default defineComponent({
  name: 'EvalLayout',
  setup() {
    return () => <RouterView />;
  },
});
