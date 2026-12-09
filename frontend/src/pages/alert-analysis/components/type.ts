export interface TicketFormData {
  desc: string;
  tags: string[];
  reason: string;
  reach: string;
  processing: string;
  handler: string[];
  futurePlans: string;
  enableNotify: boolean;
  [key: string]: any;
}

export interface TicketDetail {
  ticketId: string;
  groupId: string;
  desc?: string;
  tags?: string[];
  reason?: string;
  reach?: string;
  processing?: string;
  handler?: string[];
  futurePlans?: string;
  enableNotify?: boolean;
  fileUrlMap?: Record<string, string>;
  atticusAgentName?: string;
  atticusReportVersion?: string;
  atticusTraceId?: string;
}
