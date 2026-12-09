import { BookOutlined, SettingOutlined } from '@ant-design/icons-vue';
import { Button, Input, Modal, message } from 'ant-design-vue';
import { defineComponent, ref } from 'vue';

import {
  getStoredAlertAdminCookie,
  setStoredAlertAdminCookie,
  SHOW_ALERT_COOKIE_SETTING,
} from '@/utils/manual-token-cookie';

const USER_MANUAL_URL = 'https://fintopia.feishu.cn/wiki/JdXvwXVBRiQMDEkEyxUcG8Fhn1c';

export default defineComponent({
  name: 'HeaderOther',
  setup() {
    const cookieModalVisible = ref(false);
    const cookieInputValue = ref('');

    const openCookieModal = () => {
      cookieInputValue.value = getStoredAlertAdminCookie();
      cookieModalVisible.value = true;
    };

    const saveCookieAndClose = () => {
      const val = (cookieInputValue.value || '').trim();
      setStoredAlertAdminCookie(val);
      cookieModalVisible.value = false;
      message.success(val ? '已保存，告警相关请求将自动带此 Cookie' : '已清除');
    };

    return () => (
      <div style={{ display: 'flex', alignItems: 'center', gap: '12px', marginRight: '35px' }}>
        {SHOW_ALERT_COOKIE_SETTING && (
          <Button
            type="link"
            size="small"
            icon={<SettingOutlined />}
            onClick={openCookieModal}
            style={{ color: 'var(--color-gray)', padding: '0 6px' }}
          >
            Cookie
          </Button>
        )}
        <Button
          type="link"
          size="small"
          icon={<BookOutlined />}
          href={USER_MANUAL_URL}
          target="_blank"
          rel="noopener noreferrer"
          style={{ color: 'var(--color-gray)', padding: '0 6px' }}
        >
          使用手册
        </Button>
        {SHOW_ALERT_COOKIE_SETTING && (
          <Modal
            open={cookieModalVisible.value}
            title=" Cookie注入（非生产环境）"
            okText="保存"
            cancelText="取消"
            onOk={saveCookieAndClose}
            onCancel={() => (cookieModalVisible.value = false)}
            width={560}
            destroyOnClose
          >
            <p
              style={{
                marginBottom: '8px',
                fontSize: '13px',
                color: 'var(--color-gray)',
              }}
            >
            </p>
            <Input.TextArea
              v-model:value={cookieInputValue.value}
              placeholder="粘贴完整 Cookie 字符串，例如：YQG_UNITE_TOKEN_PROD=xxx"
              rows={4}
              allowClear
            />
          </Modal>
        )}
      </div>
    );
  },
});
