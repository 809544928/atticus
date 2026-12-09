/**
 * EXPERIMENT_PATCH parser.
 *
 * Mirrors the AGENT_PATCH parser in AgentHarnessPanel: scans assistant
 * markdown, extracts JSON between EXPERIMENT_PATCH / EXPERIMENT_PATCH_END
 * markers, and returns both the parsed patches and a display string with
 * the patch blocks replaced by status badges.
 *
 * Pure function — no Vue / React / DOM. D2 (applyExperimentPatch) and
 * D3 (ExperimentHarnessPanel) consume the output.
 */

const PATCH_BEGIN = '<!-- EXPERIMENT_PATCH -->';
const PATCH_END = '<!-- EXPERIMENT_PATCH_END -->';

export interface ExperimentPatch {
  name?: string;
  description?: string;
  spec?: {
    datasource?: string;
    sampler?: Record<string, any>;
    evaluators?: any[];
    calibrators?: any[];
    result_spec?: { agreements?: any[] };
    analyzer_spec?: Record<string, any> | null;
    phase_timeouts?: Record<string, number>;
  };
}

/** patch 块内识别字段对应的中文标签，用于"已写入: xxx"提示。 */
const FIELD_LABELS: Record<string, string> = {
  name: '实验名',
  description: '描述',
  'spec.datasource': '数据源',
  'spec.sampler': '采样配置',
  'spec.evaluators': '评估器',
  'spec.calibrators': '校准器',
  'spec.result_spec': '一致性配置',
  'spec.analyzer_spec': '报告分析',
  'spec.phase_timeouts': '阶段超时',
};

/** Best-effort 清理 LLM 输出的常见噪音，让 JSON.parse 更稳：
 *  - 去掉 ```json``` / ``` 围栏
 *  - 去掉行注释 `// ...` 与块注释
 *  - 去掉数组/对象尾部逗号
 *  失败时返回原文，让上层捕获异常并提示。 */
function sanitizeJsonish(raw: string): string {
  let s = raw.trim();
  s = s.replace(/^```(?:json|jsonc)?\s*\n?/i, '');
  s = s.replace(/\n?```\s*$/i, '');
  s = s.replace(/\/\*[\s\S]*?\*\//g, '');
  s = s.replace(/(^|[^:])\/\/[^\n\r]*/g, '$1');
  s = s.replace(/,(\s*[}\]])/g, '$1');
  return s.trim();
}

interface PatchBlockResult {
  patch: ExperimentPatch | null;
  appliedLabels: string[];
  failReason: string;
}

function classifyPatchBlock(rawJson: string): PatchBlockResult {
  if (!rawJson.trim()) {
    return { patch: null, appliedLabels: [], failReason: '空 patch 块' };
  }
  let parsed: any;
  try {
    parsed = JSON.parse(sanitizeJsonish(rawJson));
  } catch (e: any) {
    return {
      patch: null,
      appliedLabels: [],
      failReason: `JSON 解析错误：${e?.message || '未知'}`,
    };
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return { patch: null, appliedLabels: [], failReason: 'patch 不是 JSON 对象' };
  }

  const labels: string[] = [];
  if (typeof parsed.name === 'string') labels.push(FIELD_LABELS.name);
  if (typeof parsed.description === 'string') labels.push(FIELD_LABELS.description);

  const spec = parsed.spec;
  if (spec && typeof spec === 'object') {
    if (typeof spec.datasource === 'string') labels.push(FIELD_LABELS['spec.datasource']);
    if (spec.sampler && typeof spec.sampler === 'object') labels.push(FIELD_LABELS['spec.sampler']);
    if (Array.isArray(spec.evaluators)) labels.push(FIELD_LABELS['spec.evaluators']);
    if (Array.isArray(spec.calibrators)) labels.push(FIELD_LABELS['spec.calibrators']);
    if (spec.result_spec && Array.isArray(spec.result_spec.agreements)) {
      labels.push(FIELD_LABELS['spec.result_spec']);
    }
    // analyzer_spec：null 也算一次写入（关闭 analyzer）。
    if ('analyzer_spec' in spec) labels.push(FIELD_LABELS['spec.analyzer_spec']);
    if (spec.phase_timeouts && typeof spec.phase_timeouts === 'object') {
      labels.push(FIELD_LABELS['spec.phase_timeouts']);
    }
  }

  if (labels.length === 0) {
    const keys = Object.keys(parsed);
    const uiShapeKeys = ['pairs', 'calibrator', 'evaluator', 'agreement', 'sampler', 'basic'];
    const usedUiKey = keys.find((k) => uiShapeKeys.includes(k));
    const hint = usedUiKey
      ? `不支持 "${usedUiKey}" 作为顶层 key——请用 spec.evaluators / spec.calibrators / spec.result_spec.agreements 等标准路径，且数组字段必须给完整数组`
      : 'patch 内没有可识别的字段（字段名拼写错误？或值不是合法类型）';
    return {
      patch: null,
      appliedLabels: [],
      failReason: hint,
    };
  }

  return { patch: parsed as ExperimentPatch, appliedLabels: labels, failReason: '' };
}

/**
 * 一次扫描同时产出 patches + 用于展示的对话文本：
 * - 解析成功的 patch 块 → "_[已写入：实验名、采样配置]_"
 * - 解析失败的 patch 块 → "_[⚠️ 配置写入失败：xxx]_"，避免对话里说"已写入"但表单实际没动。
 * - 未闭合的 patch 块（仍在流式输出）→ "_[AI 正在写入配置]_"
 */
export function parseAndStripExperimentPatches(content: string): {
  patches: ExperimentPatch[];
  display: string;
} {
  if (!content) return { patches: [], display: '' };

  const patches: ExperimentPatch[] = [];
  let display = '';
  let cursor = 0;

  while (cursor < content.length) {
    const begin = content.indexOf(PATCH_BEGIN, cursor);
    if (begin === -1) {
      display += content.slice(cursor);
      break;
    }
    display += content.slice(cursor, begin);
    const end = content.indexOf(PATCH_END, begin + PATCH_BEGIN.length);
    if (end === -1) {
      // 未闭合 — 流式输出中。
      display += '\n_[AI 正在写入配置]_\n';
      cursor = content.length;
      break;
    }
    const raw = content.slice(begin + PATCH_BEGIN.length, end).trim();
    cursor = end + PATCH_END.length;

    const result = classifyPatchBlock(raw);
    if (result.patch) {
      patches.push(result.patch);
      display += `_[已写入：${result.appliedLabels.join('、')}]_`;
    } else {
      display += `_[⚠️ 配置写入失败：${result.failReason}]_`;
    }
  }

  return { patches, display };
}
