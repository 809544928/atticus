/**
 * 业务线枚举（与后端 src/atticus/infra/business_lines.py 保持一致）。
 * 存储 & 展示值统一用中文 cnName；变更靠改代码发版。
 */
export const BUSINESS_LINES: string[] = [
  '运维',
  '业务决策中台',
  'ai中台',
  '大数据',
  '内部服务',
  '前端',
  '风控',
  '测试',
  '现金借贷',
  '征信',
  '基础架构',
];

export const BUSINESS_LINE_OPTIONS = BUSINESS_LINES.map((v) => ({
  label: v,
  value: v,
}));

/** 业务线 Tag 醒目色；自由标签用中性色 default。 */
export const BUSINESS_LINE_TAG_COLOR = 'blue';
export const FREE_TAG_COLOR = 'default';

/** 自由标签数量上限（与后端 business_lines.TAG_MAX_COUNT 一致）。 */
export const TAG_MAX_COUNT = 5;

export function isValidBusinessLine(value?: string | null): boolean {
  return !!value && BUSINESS_LINES.includes(value);
}
