import axios from 'axios';
import { assign, customGet, customPost } from '@yqg/resource';

export const uploadChatImage = async (file: File): Promise<string> => {
  const formData = new FormData();
  formData.append('file', file);
  const res = await axios.post('/atticus/chat/upload-image', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
  const body = res?.data?.body;
  if (!body?.imageUrl) throw new Error(res?.data?.status?.detail || '图片上传失败');
  return body.imageUrl as string;
};

export default assign({
  urlPrefix: '/atticus/chat',

  listSessions: customGet('sessions'),

  getSessionDetail: customGet('session/detail'),

  /** History for alert_discuss: user_id + ticketId + source=alert_discuss */
  getAlertDiscussHistory: customGet('alert-discuss/history'),

  /** History for inspection_discuss: user_id + ticketId (taskId) */
  getInspectionDiscussHistory: customGet('inspection-discuss/history'),

  /** History for quality_risk_discuss: user_id + ticketId (scan ticket) */
  getQualityRiskDiscussHistory: customGet('quality-risk-discuss/history'),

  getPendingTrace: customGet('session/pendingTrace'),

  deleteSessions: customPost('sessions/delete'),

  sendMessage: customPost('send'),

  openChat: customPost('open-send'),

  listAgents: customGet('agents'),

  /** Create a share link for a conversation */
  createShare: customPost('share'),

  /** Get shared conversation by shareId */
  getShare: customGet('share/:shareId'),

  /** Fork a shared conversation into a new session */
  forkShare: customPost('share/:shareId/fork'),
});
