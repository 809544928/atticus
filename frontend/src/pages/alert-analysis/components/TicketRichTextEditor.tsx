import { message } from 'ant-design-vue';
import { type Ref, PropType, computed, defineComponent } from 'vue';

import AlertEditor from '@/components/RichTextEditor/index.vue';
import AlertAnalysisResource from '@/resources/alert-analysis';

/** 与工单富文本表单项一致的工具栏：仅上传 / 删除图片 */
const TICKET_EDITOR_TOOLBAR = {
  toolbarKeys: ['uploadImage', 'deleteImage'],
} as const;

function formatHtmlToText(html: string, imageKeyToUrlMap: Record<string, string>): string {
  if (!html) return '';

  const urlToKeyMap: Record<string, string> = {};
  Object.keys(imageKeyToUrlMap).forEach((key) => {
    urlToKeyMap[imageKeyToUrlMap[key]] = key;
  });

  const imgRegex = /<img[^>]+src="([^"]+)"[^>]*>/g;
  const parseImgToKey = html.replace(imgRegex, (match, url) => {
    const key = urlToKeyMap[url];
    return key ? `\${image:${key}}` : match;
  });

  const textRegex = /<[^>]+>|\s+/g;
  const endTag = '</p>';
  const text = parseImgToKey.replace(textRegex, (match, offset) => {
    if (match === endTag) {
      return offset + endTag.length === parseImgToKey.length ? '' : '\n';
    }
    if (match === ' ') {
      return match;
    }
    return '';
  });

  return text;
}

function formatTextToHtml(text: string, imageKeyToUrlMap: Record<string, string>): string {
  if (!text) return '';

  return (
    '<p>' +
    text
      .replace(/\$\{image:(.*?)\}/g, (match, key) => {
        const url = imageKeyToUrlMap[key];
        return url ? `<img src="${url}" alt="" style="width: 180px;"/>` : match;
      })
      .replaceAll('\n', '</p><p>') +
    '</p>'
  );
}

export default defineComponent({
  name: 'TicketRichTextEditor',
  props: {
    value: {
      type: String,
      required: true,
    },
    placeholder: {
      type: String,
      default: '',
    },
    height: {
      type: String,
      default: '150px',
    },
    fileUrlMap: {
      type: Object as PropType<Ref<Record<string, string>>>,
      required: true,
    },
  },
  emits: {
    change: (_storageText: string) => true,
  },
  setup(props, { emit }) {
    const displayHtml = computed(() =>
      formatTextToHtml(props.value, props.fileUrlMap.value),
    );

    const uploadImage = async (file: File) => {
      try {
        const formData = new FormData();
        formData.append('file', file);
        const res = await AlertAnalysisResource.uploadFile(formData, {
          hideLoading: true,
        });
        const body = res?.data?.body;
        if (body?.url && body?.key) {
          const map = props.fileUrlMap;
          const urlMap = { ...map.value };
          urlMap[body.key] = body.url;
          map.value = urlMap;
          return {
            url: body.url,
            alt: '',
            href: body.url,
          };
        }
        throw new Error('Upload failed');
      } catch (e) {
        console.error('Upload image failed:', e);
        message.error('图片上传失败');
        throw e;
      }
    };

    const onEditorChange = (html: string) => {
      emit('change', formatHtmlToText(html, props.fileUrlMap.value));
    };

    return () => (
      <AlertEditor
        value={displayHtml.value}
        onChange={onEditorChange}
        placeholder={props.placeholder}
        height={props.height}
        customUploadApi={uploadImage}
        customToolbarConfig={TICKET_EDITOR_TOOLBAR}
      />
    );
  },
});
