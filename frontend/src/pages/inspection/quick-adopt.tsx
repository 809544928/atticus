import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  ExclamationCircleOutlined,
  FileTextOutlined,
  LoadingOutlined,
} from '@ant-design/icons-vue';
import { Button, Card, Result, Spin, Tag, message } from 'ant-design-vue';
import type { CSSProperties } from 'vue';
import { defineComponent, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import InspectionResource from '@/resources/inspection';

interface AdoptResultItem {
  ticket_id: string;
  report_id?: string;
  task_name?: string;
  status: 'success' | 'already_adopted' | 'no_report' | 'error';
  message: string;
}

const S: Record<string, CSSProperties> = {
  wrapper: { display: 'flex', justifyContent: 'center', alignItems: 'flex-start', minHeight: '100vh', padding: '60px 16px', background: '#f5f5f5' },
  card: { maxWidth: '560px', width: '100%', borderRadius: '8px' },
  summary: { marginBottom: '16px', fontSize: '14px', color: '#595959' },
  row: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '8px 0', borderBottom: '1px solid #f0f0f0' },
  taskName: { fontWeight: 500, fontSize: '14px', flex: 1, marginRight: '12px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' },
};

const STATUS_MAP: Record<string, { color: string; label: string }> = {
  success: { color: 'green', label: '采纳成功' },
  already_adopted: { color: 'blue', label: '已采纳' },
  no_report: { color: 'orange', label: '无报告' },
  error: { color: 'red', label: '失败' },
};

export default defineComponent({
  name: 'QuickAdopt',
  setup() {
    const route = useRoute();
    const router = useRouter();
    const loading = ref(true);
    const results = ref<AdoptResultItem[]>([]);
    const summary = ref({ total: 0, success: 0, already: 0, failed: 0 });
    const error = ref('');

    onMounted(async () => {
      const rawQuery = route.query.ticket_ids;
      const raw = Array.isArray(rawQuery) ? rawQuery.join(',') : typeof rawQuery === 'string' ? rawQuery : '';
      const ticketIds = raw.split(',').map(s => s.trim()).filter(Boolean);

      if (!ticketIds.length) {
        error.value = '缺少 ticket_ids 参数';
        loading.value = false;
        return;
      }

      try {
        const { data } = await InspectionResource.batchAdoptReports({ ticket_ids: ticketIds });
        const body = data?.body;
        if (body) {
          results.value = body.results || [];
          summary.value = {
            total: body.total || 0,
            success: body.success_count || 0,
            already: body.already_adopted_count || 0,
            failed: body.failed_count || 0,
          };
        } else {
          error.value = '服务端返回数据异常，请重试';
        }
      } catch (e: any) {
        error.value = e?.message || '请求失败';
        message.error('批量采纳请求失败');
      } finally {
        loading.value = false;
      }
    });

    const retryFailed = async () => {
      const failedIds = results.value
        .filter(r => r.status === 'error')
        .map(r => r.ticket_id);
      if (!failedIds.length) return;

      loading.value = true;
      try {
        const { data } = await InspectionResource.batchAdoptReports({ ticket_ids: failedIds });
        const body = data?.body;
        if (body?.results) {
          const retryMap = new Map<string, AdoptResultItem>(body.results.map((r: AdoptResultItem) => [r.ticket_id, r]));
          results.value = results.value.map((r): AdoptResultItem =>
            retryMap.has(r.ticket_id) ? retryMap.get(r.ticket_id)! : r,
          );
          summary.value = {
            total: results.value.length,
            success: results.value.filter(r => r.status === 'success').length,
            already: results.value.filter(r => r.status === 'already_adopted').length,
            failed: results.value.filter(r => r.status !== 'success' && r.status !== 'already_adopted').length,
          };
        }
      } catch {
        message.error('重试失败');
      } finally {
        loading.value = false;
      }
    };

    const goHistory = (traceId: string) => {
      router.push({ path: '/inspection/history', query: { traceId } });
    };

    return () => (
      <div style={S.wrapper}>
        <Card style={S.card} bordered={false}>
          {loading.value ? (
            <div style={{ textAlign: 'center', padding: '40px 0' }}>
              <Spin indicator={<LoadingOutlined style={{ fontSize: '32px' }} spin />} />
              <div style={{ marginTop: '16px', color: '#8c8c8c' }}>正在采纳...</div>
            </div>
          ) : error.value ? (
            <Result
              status="error"
              title="操作失败"
              subTitle={error.value}
              extra={[
                <Button onClick={() => router.push('/inspection/history')}>前往巡检历史</Button>,
              ]}
            />
          ) : (
            <>
              <div style={{ textAlign: 'center', marginBottom: '20px' }}>
                {summary.value.failed === 0 ? (
                  <CheckCircleOutlined style={{ fontSize: '48px', color: '#52c41a' }} />
                ) : (
                  <ExclamationCircleOutlined style={{ fontSize: '48px', color: '#faad14' }} />
                )}
                <h2 style={{ marginTop: '12px', marginBottom: '4px' }}>
                  {summary.value.failed === 0 ? '采纳完成' : '部分完成'}
                </h2>
              </div>

              <div style={S.summary}>
                共 {summary.value.total} 条
                {summary.value.success > 0 && <span>，成功 <b style={{ color: '#52c41a' }}>{summary.value.success}</b></span>}
                {summary.value.already > 0 && <span>，已采纳 <b style={{ color: '#1890ff' }}>{summary.value.already}</b></span>}
                {summary.value.failed > 0 && <span>，失败 <b style={{ color: '#ff4d4f' }}>{summary.value.failed}</b></span>}
              </div>

              {results.value.map(r => {
                const cfg = STATUS_MAP[r.status] || STATUS_MAP.error;
                return (
                  <div style={S.row} key={r.ticket_id}>
                    <span style={S.taskName}>{r.task_name || r.ticket_id}</span>
                    <Tag color={cfg.color}>{cfg.label}</Tag>
                    {r.status !== 'no_report' && (
                      <Button
                        type="link"
                        size="small"
                        icon={<FileTextOutlined />}
                        onClick={() => goHistory(r.ticket_id)}
                      >查看</Button>
                    )}
                  </div>
                );
              })}

              <div style={{ marginTop: '20px', textAlign: 'center' }}>
                {summary.value.failed > 0 && (
                  <Button type="primary" onClick={retryFailed} style={{ marginRight: '12px' }}>
                    重试失败项
                  </Button>
                )}
                <Button onClick={() => router.push('/inspection/history')}>
                  前往巡检历史
                </Button>
              </div>
            </>
          )}
        </Card>
      </div>
    );
  },
});
