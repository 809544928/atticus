import { assign, customDelete, customGet, customPost, customPut } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/ticket',

  /** 工单列表（分页 / 全文 / 多维筛选 / 排序 / KPI 计数） */
  listTickets: customGet(''),
  /** 工单详情（含事件流 + 最新分析报告） */
  getTicketDetail: customGet(':ticketId'),
  /** 前端人工建单 */
  createTicket: customPost('create'),
  /** 编辑工单元数据（无权限校验，所有登录用户可编辑） */
  updateTicket: customPut(':ticketId'),
  /** 确认已修复 → 待验证 */
  confirm: customPost(':ticketId/confirm'),
  /** 重新分析 → 分析中 */
  reanalyze: customPost(':ticketId/reanalyze'),
  /** 误报关闭 → 已关闭 */
  falsePositive: customPost(':ticketId/false-positive'),
  /** 人工判定（pass 关闭 / fail 退回） */
  manualVerify: customPost(':ticketId/manual-verify'),
  /** 设为生效分析版本（仅 pending_confirm 状态） */
  setEffectiveAnalysis: customPost(':ticketId/set-effective-analysis'),
  /** 删除工单（负责人或创建人）：级联删除事件 */
  deleteTicket: customDelete(':ticketId'),
});
