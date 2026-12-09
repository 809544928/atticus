import { assign, customGet, customPost, customPut, customDelete, RequestMappingParamWithoutMethod } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/alert-analysis',

  getResult: customGet('result'),

  listGroups: customGet('groups'),

  listGroupTags: customGet('group-tags'),
  listGroupTagsMembers: customGet('group-tags/members'),
  getGroupTags: customGet('group-tags/:groupId'),
  putGroupTags: customPut('group-tags/:groupId'),
  deleteGroupTags: customDelete('group-tags/:groupId'),

  listEmployees: customGet('employees'),

  listTickets: customGet('tickets'),

  reanalyze: customPost<{ ticketId: string; agentName?: string }>('reanalyze'),

  getTicketDetail: customGet('ticket/detail'),

  getReasonTags: customGet('reason-tags'),

  uploadFile: customPost({url: 'file/upload',
    headers: {
      'Content-Type': 'multipart/form-data'
    }
  } as RequestMappingParamWithoutMethod),

  adoptToForm: customPost('auto-fill'),

  processTicket: customPost('ticket/process'),
});