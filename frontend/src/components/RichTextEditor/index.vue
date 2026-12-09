<template>
    <div class="editor">
        <Toolbar
            v-if="!hideToolbar"
            style="border-bottom: 1px solid #ccc;"
            :editor="editorRef"
            :default-config="toolbarConfig"
            :mode="mode"
        />
        <Editor
            v-model="valueHtml"
            :style="{height: height}"
            :default-config="editorConfig"
            :mode="mode"
            @onCreated="handleCreated"
        />
    </div>
</template>
<script setup lang="ts">
import '@wangeditor/editor/dist/css/style.css'; // 引入 css
import {Editor, Toolbar} from '@wangeditor/editor-for-vue';
import {onBeforeUnmount, ref, shallowRef, watch} from 'vue';

import {getUploadImage} from './img-config';
// 编辑器实例，必须用 shallowRef
const editorRef = shallowRef();
const props = defineProps({
  defaultValue: {
    type: String,
    default: ''
  },
  height: {
    type: String,
    default: '500px'
  },
  // 自定义上传图片的接口
  customUploadApi: {
    type: Function,
    default: () => null
  },
  uploadOptions: {
    type: Object,
    default: () => ({})
  },
  hideToolbar: {
    type: Boolean,
    default: false
  },
  value: {
    type: String,
    default: ''
  },
  placeholder: {
    type: String,
    default: ''
  },
  customToolbarConfig: {
    type: Object,
    default: () => ({})
  }
});

const mode = ref('default'); //mode: 'default' 或 'simple'
// 内容 HTML
const valueHtml = ref(props.value);
const emit = defineEmits(['change']);
watch(valueHtml, val => {
  if (val === props.value) return;
  emit('change', val);
});

watch(() => props.value, val => {
  if (val === valueHtml.value) return;
  valueHtml.value = val;
});

const toolbarConfig = props.customToolbarConfig || {};
const editorConfig = (() => {
    let uploadImageConfig: any = {};
    if (props.customUploadApi) {
      uploadImageConfig.customUpload = async (file: any, insertFn) => {
        const result = await props.customUploadApi(file);
        const {url, alt} = result;
        insertFn(url, alt);
      };
    } else {
      uploadImageConfig = getUploadImage(props.uploadOptions);
    }

    return {
      placeholder: props.placeholder || '请输入...',
      MENU_CONF: {
        uploadImage: {
          ...uploadImageConfig
        }
      }
    };
})();

// 组件销毁时，也及时销毁编辑器
onBeforeUnmount(() => {
    const editor = editorRef.value;
    if (editor == null) return;
    editor.destroy();
});

const handleCreated = editor => {
  editorRef.value = editor; // 记录 editor 实例，重要！
};

defineExpose({
  value: valueHtml
});

</script>
<style scoped lang="less">
.editor {
    border: 1px solid #ccc;
    border-radius: 4px;
    overflow: hidden;
}
</style>
