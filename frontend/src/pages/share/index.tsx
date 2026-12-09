import {
  ForkOutlined,
  LinkOutlined,
  LoadingOutlined,
  ShareAltOutlined,
  UserOutlined,
} from '@ant-design/icons-vue';
import { Button, Image, Result, Spin, message } from 'ant-design-vue';
import { computed, defineComponent, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import ChatResource from '@/resources/chat';

import type { ShareInfo, ShareMessageSnapshot } from '../console/types';
import { renderMarkdown } from '../console/markdown';

const SHARE_TYPE_LABELS: Record<string, string> = {
  chat: '对话',
  alert_discuss: '告警分析讨论',
  inspection_discuss: '巡检讨论',
  sop_harness: 'SOP 优化对话',
  inspection_harness: '巡检指令优化对话',
  agent_harness: 'Agent 助填对话',
};

export default defineComponent({
  name: 'SharePage',
  setup() {
    const route = useRoute();
    const router = useRouter();

    const loading = ref(true);
    const error = ref('');
    const shareInfo = ref<ShareInfo | null>(null);
    const messages = ref<ShareMessageSnapshot[]>([]);
    const forking = ref(false);

    const shareId = computed(() => route.params.shareId as string);

    const fetchShare = async () => {
      loading.value = true;
      error.value = '';
      try {
        const res = await ChatResource.getShare({ shareId: shareId.value });
        const body = res?.data?.body;
        const status = res?.data?.status;
        if (status?.code !== 0) {
          error.value = status?.detail || '加载失败';
          return;
        }
        shareInfo.value = body?.shareInfo || null;
        messages.value = body?.messages || [];
      } catch (e: any) {
        error.value = e?.response?.data?.status?.detail || '加载失败';
      } finally {
        loading.value = false;
      }
    };

    const handleFork = async () => {
      if (forking.value) return;
      forking.value = true;
      try {
        const res = await ChatResource.forkShare({ shareId: shareId.value });
        const body = res?.data?.body;
        const status = res?.data?.status;
        if (status?.code !== 0) {
          message.error(status?.detail || 'Fork 失败');
          return;
        }
        message.success('已创建新对话，正在跳转...');
        router.push({ path: '/', query: { sessionId: body.sessionId } });
      } catch {
        message.error('操作失败，请重试');
      } finally {
        forking.value = false;
      }
    };

    const handleCopyLink = async () => {
      try {
        await navigator.clipboard.writeText(window.location.href);
        message.success('链接已复制');
      } catch {
        message.error('复制失败');
      }
    };

    const formatDate = (dateStr?: string | null) => {
      if (!dateStr) return '';
      const d = new Date(dateStr);
      return d.toLocaleDateString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' });
    };

    onMounted(fetchShare);

    return () => {
      if (loading.value) {
        return (
          <div style={S.loadingWrapper}>
            <Spin size="large" tip="加载分享内容..." />
          </div>
        );
      }

      if (error.value || !shareInfo.value) {
        return (
          <div style={S.loadingWrapper}>
            <Result
              status="warning"
              title="无法查看"
              subTitle={error.value || '分享链接不存在或已过期'}
              v-slots={{
                extra: () => (
                  <Button type="primary" onClick={() => router.push('/')}>
                    返回首页
                  </Button>
                ),
              }}
            />
          </div>
        );
      }

      const info = shareInfo.value;
      const typeLabel = SHARE_TYPE_LABELS[info.shareType] || info.shareType;

      return (
        <div style={S.page}>
          {/* Header */}
          <div style={S.header}>
            <div style={S.headerLeft}>
              <ShareAltOutlined style={{ fontSize: '20px', color: 'var(--color-primary)' }} />
              <div>
                <div style={S.headerTitle}>{info.createdByName || info.createdBy} 分享的对话</div>
                <div style={S.headerMeta}>
                  来源：{typeLabel} · {formatDate(info.createdAt)} · 有效期至 {formatDate(info.expiresAt)}
                </div>
              </div>
            </div>
            <div style={S.headerRight}>
              <Button size="small" icon={<LinkOutlined />} onClick={handleCopyLink}>
                复制链接
              </Button>
            </div>
          </div>

          {/* Messages */}
          <div style={S.messagesArea}>
            <div style={S.messagesInner}>
              {messages.value.map((msg, idx) => {
                const isUser = msg.role === 'user';
                return (
                  <div
                    key={idx}
                    style={{
                      ...S.messageWrapper,
                      alignItems: isUser ? 'flex-end' : 'flex-start',
                    }}
                  >
                    <div style={isUser ? S.messageContentUser : S.messageContentBot}>
                      {!isUser && (
                        <div style={S.botLabel}>Atticus</div>
                      )}
                      {isUser && (
                        <div style={S.userLabel}>
                          <UserOutlined style={{ fontSize: '11px' }} />
                          {info.createdByName || info.createdBy}
                        </div>
                      )}
                      <div
                        class={!isUser ? 'markdown-body' : ''}
                        style={isUser ? S.userBubble : S.botBubble}
                        {...(!isUser && msg.content ? { innerHTML: renderMarkdown(msg.content) } : {})}
                      >
                        {isUser ? (
                          <>
                            {msg.imageUrls && msg.imageUrls.length > 0 && (
                              <div style={{ display: 'flex', flexWrap: 'wrap' as const, gap: '6px', marginBottom: msg.content ? '8px' : '0' }}>
                                <Image.PreviewGroup>
                                  {msg.imageUrls.map((url, i) => (
                                    <Image
                                      key={i}
                                      src={url}
                                      alt={`图片${i + 1}`}
                                      width={200}
                                      style={{ maxHeight: '200px', borderRadius: '8px', objectFit: 'cover' as const, cursor: 'pointer' }}
                                    />
                                  ))}
                                </Image.PreviewGroup>
                              </div>
                            )}
                            {msg.content}
                          </>
                        ) : null}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Footer */}
          {info.allowContinue && (
            <div style={S.footer}>
              <Button
                type="primary"
                size="large"
                icon={forking.value ? <LoadingOutlined /> : <ForkOutlined />}
                loading={forking.value}
                onClick={handleFork}
              >
                接着聊一下
              </Button>
            </div>
          )}
        </div>
      );
    };
  },
});

const S = {
  page: {
    display: 'flex',
    flexDirection: 'column' as const,
    height: 'calc(100vh - 64px)',
    backgroundColor: '#fafafa',
  },
  loadingWrapper: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    height: 'calc(100vh - 64px)',
  },
  header: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '16px 32px',
    backgroundColor: '#fff',
    borderBottom: '1px solid var(--color-border)',
  },
  headerLeft: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
  },
  headerRight: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
  },
  headerTitle: {
    fontSize: '16px',
    fontWeight: '600',
    color: 'var(--color-black)',
  },
  headerMeta: {
    fontSize: '12px',
    color: 'var(--color-gray)',
    marginTop: '2px',
  },
  messagesArea: {
    flex: 1,
    overflow: 'auto',
    padding: '24px 32px',
  },
  messagesInner: {
    maxWidth: '900px',
    margin: '0 auto',
  },
  messageWrapper: {
    display: 'flex',
    flexDirection: 'column' as const,
    marginBottom: '20px',
  },
  messageContentUser: {
    maxWidth: '70%',
  },
  messageContentBot: {
    maxWidth: '85%',
  },
  userLabel: {
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
    fontSize: '12px',
    color: 'var(--color-gray)',
    marginBottom: '4px',
    justifyContent: 'flex-end',
  },
  botLabel: {
    fontSize: '13px',
    fontWeight: '500',
    color: 'var(--color-gray)',
    marginBottom: '6px',
  },
  userBubble: {
    backgroundColor: '#EEF1FA',
    borderRadius: '12px',
    padding: '10px 16px',
    fontSize: '14px',
    lineHeight: '1.7',
    color: 'var(--color-black)',
  },
  botBubble: {
    backgroundColor: 'transparent',
    padding: '0',
    fontSize: '14px',
    lineHeight: '1.7',
    color: 'var(--color-black)',
  },
  footer: {
    display: 'flex',
    justifyContent: 'center',
    padding: '20px 32px',
    backgroundColor: '#fff',
    borderTop: '1px solid var(--color-border)',
  },
};
