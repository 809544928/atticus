import { Button, Tooltip, message as antMessage } from 'ant-design-vue';
import { CloseOutlined, PictureOutlined, SendOutlined } from '@ant-design/icons-vue';
import { defineComponent, nextTick, ref } from 'vue';
import { uploadChatImage } from '@/resources/chat';

export interface ChatInputProps {
  value: string;
  imageUrls: string[];
  disabled?: boolean;
  placeholder?: string;
  rows?: number;
  onSend: () => void;
  onValueChange: (val: string) => void;
  onImageUrlsChange: (urls: string[]) => void;
}

export const ChatInput = defineComponent({
  name: 'ChatInput',
  props: {
    value: { type: String, required: true },
    imageUrls: { type: Array as () => string[], required: true },
    disabled: { type: Boolean, default: false },
    placeholder: { type: String, default: '输入你的问题...' },
    rows: { type: Number, default: 1 },
    onSend: { type: Function as () => () => void, required: true },
    onValueChange: { type: Function as () => (val: string) => void, required: true },
    onImageUrlsChange: { type: Function as () => (urls: string[]) => void, required: true },
  },
  setup(props) {
    const fileInputRef = ref<HTMLInputElement | null>(null);
    const textareaRef = ref<HTMLTextAreaElement | null>(null);
    const uploading = ref(false);

    const canSend = () => !props.disabled && !uploading.value && (props.value.trim().length > 0 || props.imageUrls.length > 0);

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (canSend()) props.onSend();
      }
    };

    const uploadFiles = async (files: File[]) => {
      if (!files.length) return;
      uploading.value = true;
      const newUrls = [...props.imageUrls];
      for (const file of files) {
        try {
          const url = await uploadChatImage(file);
          newUrls.push(url);
        } catch (err: any) {
          antMessage.error(err?.message || '图片上传失败');
        }
      }
      props.onImageUrlsChange(newUrls);
      uploading.value = false;
      nextTick(() => textareaRef.value?.focus());
    };

    const handlePaste = async (e: ClipboardEvent) => {
      const imageFiles = Array.from(e.clipboardData?.items || [])
        .filter((item) => item.type.startsWith('image/'))
        .map((item) => item.getAsFile())
        .filter((f): f is File => f !== null);
      if (!imageFiles.length) return;
      e.preventDefault();
      await uploadFiles(imageFiles);
    };

    const handleFileChange = async (e: Event) => {
      const input = e.target as HTMLInputElement;
      const files = Array.from(input.files || []);
      await uploadFiles(files);
      input.value = '';
    };

    const removeImage = (index: number) => {
      const newUrls = props.imageUrls.filter((_, i) => i !== index);
      props.onImageUrlsChange(newUrls);
    };

    return () => (
      <div
        style={{
          position: 'relative',
          border: '1px solid var(--color-border)',
          borderRadius: 'var(--radius-lg)',
          backgroundColor: 'var(--color-white)',
          transition: 'border-color var(--duration-fast) ease, box-shadow var(--duration-fast) ease',
          boxShadow: 'var(--shadow-sm)',
          overflow: 'hidden',
        }}
        class="input-card"
      >
        {/* 图片预览区 */}
        {props.imageUrls.length > 0 && (
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap' as const,
              gap: '8px',
              padding: '10px 16px 0',
            }}
          >
            {props.imageUrls.map((url, index) => (
              <div
                key={url}
                style={{
                  position: 'relative' as const,
                  width: '72px',
                  height: '72px',
                  borderRadius: 'var(--radius-sm)',
                  overflow: 'hidden',
                  border: '1px solid var(--color-border)',
                  flexShrink: 0,
                }}
              >
                <img
                  src={url}
                  alt={`图片${index + 1}`}
                  style={{ width: '100%', height: '100%', objectFit: 'cover' as const }}
                />
                <button
                  onClick={() => removeImage(index)}
                  style={{
                    position: 'absolute' as const,
                    top: '2px',
                    right: '2px',
                    width: '18px',
                    height: '18px',
                    borderRadius: '50%',
                    backgroundColor: 'rgba(0,0,0,0.5)',
                    border: 'none',
                    cursor: 'pointer',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    padding: 0,
                    color: '#fff',
                    fontSize: '10px',
                  }}
                >
                  <CloseOutlined />
                </button>
              </div>
            ))}
          </div>
        )}

        {/* 文字输入区 */}
        <textarea
          ref={textareaRef}
          style={{
            width: '100%',
            minHeight: '52px',
            maxHeight: '160px',
            padding: '14px 96px 14px 16px',
            fontSize: 'var(--text-base)',
            lineHeight: '1.6',
            border: 'none',
            outline: 'none',
            resize: 'none' as const,
            backgroundColor: 'transparent',
            fontFamily: 'inherit',
            color: 'var(--color-black)',
          }}
          value={props.value}
          onInput={(e: any) => props.onValueChange(e.target.value)}
          onKeydown={handleKeyDown}
          onPaste={handlePaste}
          placeholder={props.placeholder}
          disabled={props.disabled || uploading.value}
          rows={props.rows}
        />

        {/* 图片上传按钮 */}
        <input
          ref={fileInputRef}
          type="file"
          accept="image/jpeg,image/png,image/gif,image/webp"
          multiple
          style={{ display: 'none' }}
          onChange={handleFileChange}
        />
        <Tooltip title="上传图片">
          <button
            onClick={() => fileInputRef.value?.click()}
            disabled={props.disabled || uploading.value}
            style={{
              position: 'absolute' as const,
              right: '52px',
              bottom: '10px',
              width: '34px',
              height: '34px',
              borderRadius: 'var(--radius-sm)',
              border: 'none',
              backgroundColor: 'transparent',
              cursor: props.disabled || uploading.value ? 'not-allowed' : 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              padding: 0,
              color: uploading.value ? 'var(--color-primary)' : 'var(--color-gray)',
              fontSize: '20px',
              transition: 'color 0.15s ease',
            }}
          >
            <PictureOutlined spin={uploading.value} />
          </button>
        </Tooltip>

        {/* 发送按钮 */}
        <Button
          type="primary"
          style={{
            position: 'absolute' as const,
            right: '10px',
            bottom: '10px',
            width: '34px',
            height: '34px',
            borderRadius: 'var(--radius-sm)',
            fontSize: '15px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 0,
            ...(canSend() ? {} : {
              backgroundColor: 'var(--color-gray-light)',
              borderColor: 'var(--color-gray-light)',
              color: 'var(--color-gray)',
              boxShadow: 'none',
            }),
          }}
          disabled={!canSend()}
          onClick={() => props.onSend()}
          icon={<SendOutlined />}
        />
      </div>
    );
  },
});
