/**
 * Pure-function merger: apply an EXPERIMENT_PATCH to an
 * ExperimentFormValue and report which leaf paths changed
 * (for highlight + auto-scroll).
 *
 * Goals:
 *  - mechanical, no side effects, no DOM
 *  - mirror the legacy ``hydrateExperimentForm`` shape choices: pairs
 *    are UI-shaped ({ evaluator, calibrator, agreement, ... }) but the
 *    AI sends spec-shaped arrays (evaluators[], calibrators[],
 *    result_spec.agreements[]). We re-zip them back into pairs.
 *  - changedPaths uses dotted notation (``basic.name`` /
 *    ``sampler.rate`` / ``pairs[0].evaluator.name``) keyed off
 *    ``data-field-path`` markers in the form template.
 *  - evaluators / calibrators that match an existing item by
 *    evaluator_id or name are field-merged (AI wins on fields it sent,
 *    user wins on the rest) — no conflict banner needed.
 */

import dayjs from 'dayjs';

import type {
  ExperimentFormValue,
} from './ExperimentForm';
import {
  makeEmptyPair,
  mapEvaluator,
  newMetadataFilterRow,
  type AgreementConfig,
  type EvalPair,
  type MetadataFilterRow,
} from '../experimentFormHydrate';
import type { ExperimentPatch } from './parseExperimentPatch';

/** Convert AI-sent time_range (ISO strings, in any of 3 shapes) into the
 *  ``[Dayjs, Dayjs] | null`` tuple that ant-design-vue's RangePicker
 *  needs. Passing raw strings makes ``date1.isAfter()`` throw and bricks
 *  the whole edit page (see reviveDraftFormValue for the same gotcha).
 *
 *  Accepted shapes:
 *    - ``[isoStart, isoEnd]``                 (positional, AI usually emits this)
 *    - ``{ start: iso, end: iso }``           (spec.SamplerSpec.time_range shape)
 *    - ``[Dayjs, Dayjs]``                     (already converted, pass through)
 *    - ``null`` / falsy                       (clear)
 */
function coerceTimeRange(raw: unknown): [dayjs.Dayjs, dayjs.Dayjs] | null | undefined {
  if (raw === null) return null;
  if (raw === undefined) return undefined;

  const parse = (v: unknown): dayjs.Dayjs | null => {
    if (!v) return null;
    if (dayjs.isDayjs(v)) return v as dayjs.Dayjs;
    if (typeof v === 'string' || typeof v === 'number' || v instanceof Date) {
      const d = dayjs(v as any);
      return d.isValid() ? d : null;
    }
    return null;
  };

  if (Array.isArray(raw) && raw.length === 2) {
    const a = parse(raw[0]);
    const b = parse(raw[1]);
    if (a && b) return [a, b];
    return null;
  }

  if (typeof raw === 'object' && raw !== null) {
    const obj = raw as Record<string, unknown>;
    const a = parse(obj.start ?? obj.from ?? obj.begin);
    const b = parse(obj.end ?? obj.to);
    if (a && b) return [a, b];
    return null;
  }

  return null;
}

export interface PatchApplyResult {
  next: ExperimentFormValue;
  /** Dotted paths into ExperimentFormValue that the patch changed,
   *  used to drive field-level highlight + auto-scroll. */
  changedPaths: string[];
}

/** Normalise a spec-shaped evaluator into the form-shaped
 *  ``EvaluatorFormValues``. Delegates to the canonical ``mapEvaluator``
 *  from ``experimentFormHydrate`` so selectors, prompt.output_schema,
 *  and legacy ``input_selector``/``output_selector`` fields are all
 *  handled identically to initial page hydration. Previously this was
 *  a thin shim that only touched ``output_schema`` — selectors were
 *  passed through raw, which caused form crashes (agent-typed
 *  selectors missing ``kind``/``instruction`` structure) and silent
 *  no-ops (legacy field names not recognised). */
function evaluatorFromSpec(specEv: any): any {
  if (!specEv || typeof specEv !== 'object') return specEv;
  return mapEvaluator(specEv);
}

function agreementFromSpec(rawAg: any): AgreementConfig {
  if (!rawAg || typeof rawAg !== 'object') {
    return {
      method: undefined,
      min_samples: 30,
      threshold_operator: undefined,
      threshold_value: undefined,
    };
  }
  return {
    method: rawAg.method || undefined,
    min_samples: rawAg.min_samples ?? 30,
    threshold_operator: rawAg.threshold_operator || undefined,
    threshold_value: rawAg.threshold_value ?? undefined,
  };
}

/** Merge an incoming (AI-sent) evaluator with the existing form value
 *  at the same position. When the two items share the same
 *  ``evaluator_id`` or ``name`` we treat it as a field-level update
 *  rather than a wholesale replacement — AI-sent fields override,
 *  fields the AI didn't send are preserved from ``existing``.
 *
 *  Nested object fields (``selectors``, ``prompt``, ``score_schema``)
 *  get a second-level merge so that e.g. the user editing
 *  ``selectors.input`` and the AI editing ``selectors.output``
 *  don't clobber each other. */
function mergeEvaluator(existing: any, incoming: any): any {
  if (!existing || !incoming) return mapEvaluator(incoming);
  const eid = incoming.evaluator_id || incoming.name;
  const existId = existing.evaluator_id || existing.name;
  if (!eid || !existId || eid !== existId) {
    return mapEvaluator(incoming);
  }
  const merged = { ...existing, ...incoming };
  if (existing.selectors && incoming.selectors) {
    if (
      existing.selectors.kind === 'paired'
      && incoming.selectors.kind === 'paired'
    ) {
      merged.selectors = {
        kind: 'paired',
        input: incoming.selectors.input ?? existing.selectors.input,
        output: incoming.selectors.output ?? existing.selectors.output,
      };
    }
  }
  if (existing.prompt && incoming.prompt) {
    merged.prompt = { ...existing.prompt, ...incoming.prompt };
  }
  if (existing.score_schema && incoming.score_schema) {
    merged.score_schema = { ...existing.score_schema, ...incoming.score_schema };
  }
  return mapEvaluator(merged);
}

interface RebuildPairsArgs {
  existing: EvalPair[];
  /** Provided iff the patch wrote evaluators wholesale. */
  evaluators?: any[];
  /** Provided iff the patch wrote calibrators wholesale. */
  calibrators?: any[];
  /** Provided iff the patch wrote result_spec.agreements wholesale. */
  agreements?: any[];
}

/**
 * Take spec-shaped arrays from the patch and re-zip them back into
 * UI-shaped pairs. When only some of the three arrays are supplied,
 * preserve the others from ``existing`` (positional: pair index N's
 * evaluator stays linked to pair index N's calibrator/agreement).
 *
 * For items that match an existing item by ``evaluator_id`` or ``name``,
 * fields are merged (AI wins on fields it sent, user wins on the rest)
 * so concurrent edits on different fields coexist peacefully.
 */
function rebuildPairs(args: RebuildPairsArgs): EvalPair[] {
  const patchedEvaluators = !!args.evaluators;
  const patchedCalibrators = !!args.calibrators;

  const evaluatorsIn =
    args.evaluators ?? args.existing.map((p) => p.evaluator);
  const calibratorsIn =
    args.calibrators
    ?? args.existing.map((p) => (p.enableCalibrator ? p.calibrator : null));
  const agreementsIn =
    args.agreements
    ?? args.existing
      .filter((p) => p.enableCalibrator && p.enableAgreement)
      .map((p) => ({
        primary_evaluator_id: p.evaluator.evaluator_id,
        calibrator_evaluator_id: p.calibrator.evaluator_id,
        method: p.agreement.method,
        min_samples: p.agreement.min_samples,
        threshold_operator: p.agreement.threshold_operator,
        threshold_value: p.agreement.threshold_value,
      }));

  return evaluatorsIn.map((rawEv: any, i: number) => {
    const existingPair = args.existing[i];
    const ev = patchedEvaluators && existingPair
      ? mergeEvaluator(existingPair.evaluator, rawEv)
      : evaluatorFromSpec(rawEv);
    const rawCal = calibratorsIn[i];
    const existingCal = existingPair?.enableCalibrator ? existingPair.calibrator : null;
    const cal = rawCal
      ? (patchedCalibrators && existingCal
          ? mergeEvaluator(existingCal, rawCal)
          : evaluatorFromSpec(rawCal))
      : null;

    const primaryId = (a: any) => a?.primary_evaluator_id ?? a?.primary_id;
    const calibratorId = (a: any) => a?.calibrator_evaluator_id ?? a?.calibrator_id;

    const ag = (agreementsIn as any[]).find(
      (a) =>
        a
        && (primaryId(a) === ev?.evaluator_id
          || (cal && calibratorId(a) === cal.evaluator_id)),
    )
      // Positional fallback: if the AI sent agreements but none matched
      // by ID (e.g. AI omitted IDs or used wrong field names), fall back
      // to positional pairing so the switch still gets flipped on.
      ?? ((args.agreements && (agreementsIn as any[])[i]) || undefined);

    const empty = makeEmptyPair(i);
    return {
      evaluator: ev ?? empty.evaluator,
      enableCalibrator: !!cal,
      calibrator: cal ?? empty.calibrator,
      enableAgreement: !!ag,
      agreement: agreementFromSpec(ag),
      activeTab: existingPair?.activeTab ?? 'evaluator',
    };
  });
}

/**
 * Apply ``patch`` to ``value`` and return the next value plus
 * bookkeeping for highlighting and dirty-array conflict detection.
 *
 * The merger does NOT consult the dirty set — that's the caller's job.
 * Caller pattern:
 *   const result = applyExperimentPatch(value, patch);
 *   setValue(result.next);
 *   highlight(result.changedPaths);
 */
export function applyExperimentPatch(
  value: ExperimentFormValue,
  patch: ExperimentPatch,
): PatchApplyResult {
  const changedPaths: string[] = [];
  const next: ExperimentFormValue = {
    ...value,
    basic: { ...value.basic },
    sampler: { ...value.sampler },
    pairs: value.pairs,
    calibrator_rule: { ...value.calibrator_rule },
    result: {
      ...value.result,
      phase_timeouts: { ...value.result.phase_timeouts },
    },
  };

  if (typeof patch.name === 'string') {
    next.basic.name = patch.name;
    changedPaths.push('basic.name');
  }
  if (typeof patch.description === 'string') {
    next.basic.description = patch.description;
    changedPaths.push('basic.description');
  }

  const spec = patch.spec;
  if (spec && typeof spec === 'object') {
    if (typeof spec.datasource === 'string') {
      next.basic.datasource = spec.datasource;
      changedPaths.push('basic.datasource');
    }

    if (spec.sampler && typeof spec.sampler === 'object') {
      // Shallow merge: only patch-provided sampler fields override.
      // CRITICAL: ``time_range`` MUST be coerced into a [Dayjs, Dayjs]
      // tuple before reaching the form — ant-design-vue's RangePicker
      // calls ``dayjs.isAfter()`` on the value and explodes if it's a
      // raw ISO string, which then aborts the whole render cycle (and
      // freezes the AI panel mid-stream). The form does NOT silently
      // hydrate strings on render — only the initial ``hydrate*`` /
      // ``reviveDraftFormValue`` paths do.
      const samplerPatch = { ...(spec.sampler as Record<string, unknown>) };
      if ('time_range' in samplerPatch) {
        const coerced = coerceTimeRange(samplerPatch.time_range);
        if (coerced !== undefined) {
          samplerPatch.time_range = coerced as unknown as never;
        } else {
          delete samplerPatch.time_range;
        }
      }
      // AI may emit ``metadata_filters`` (spec shape) or
      // ``metadata_filter`` (form shape) — coerce both to the form's
      // MetadataFilterRow[] (each row needs a stable ``id``).
      const rawMetaFilters = samplerPatch.metadata_filters ?? samplerPatch.metadata_filter;
      if (rawMetaFilters !== undefined) {
        delete samplerPatch.metadata_filters;
        delete samplerPatch.metadata_filter;
        if (Array.isArray(rawMetaFilters)) {
          const rows: MetadataFilterRow[] = rawMetaFilters
            .filter((f): f is Record<string, unknown> => !!f && typeof f === 'object')
            .map((f) =>
              newMetadataFilterRow({
                key: String(f.key ?? f.field ?? ''),
                operator: String(f.operator ?? 'eq'),
                value: String(f.value ?? ''),
              }),
            );
          (samplerPatch as any).metadata_filter = rows;
        } else if (rawMetaFilters === null) {
          (samplerPatch as any).metadata_filter = [];
        }
      }
      next.sampler = { ...next.sampler, ...samplerPatch } as any;
      for (const key of Object.keys(spec.sampler)) {
        changedPaths.push(`sampler.${key}`);
      }
    }

    const wantsEvaluators = Array.isArray(spec.evaluators);
    const wantsCalibrators = Array.isArray(spec.calibrators);
    const wantsAgreements = Array.isArray(spec.result_spec?.agreements);

    if (wantsEvaluators || wantsCalibrators || wantsAgreements) {
      next.pairs = rebuildPairs({
        existing: value.pairs,
        evaluators: wantsEvaluators ? (spec.evaluators as any[]) : undefined,
        calibrators: wantsCalibrators ? (spec.calibrators as any[]) : undefined,
        agreements: wantsAgreements
          ? (spec.result_spec!.agreements as any[])
          : undefined,
      });
      if (wantsEvaluators) changedPaths.push('spec.evaluators');
      if (wantsCalibrators) changedPaths.push('spec.calibrators');
      if (wantsAgreements) changedPaths.push('spec.result_spec.agreements');
    }

    if ('analyzer_spec' in spec) {
      const a = spec.analyzer_spec;
      if (a === null) {
        next.result.enable_analyzer = false;
      } else if (a && typeof a === 'object') {
        next.result.enable_analyzer = true;
        if (typeof a.prompt === 'string') {
          next.result.analyzer_instructions = a.prompt;
        } else if (typeof a.instructions === 'string') {
          next.result.analyzer_instructions = a.instructions;
        }
      }
      changedPaths.push('result.enable_analyzer');
    }

    if (spec.phase_timeouts && typeof spec.phase_timeouts === 'object') {
      const rawPt = spec.phase_timeouts as Record<string, number>;
      const mapped: Record<string, number> = {};
      if (rawPt.sample_s != null) mapped.sample_min = Math.round(rawPt.sample_s / 60);
      else if (rawPt.sample_min != null) mapped.sample_min = rawPt.sample_min;
      if (rawPt.eval_s != null) mapped.eval_min = Math.round(rawPt.eval_s / 60);
      else if (rawPt.eval_min != null) mapped.eval_min = rawPt.eval_min;
      if (rawPt.review_s != null) mapped.review_days = Math.round(rawPt.review_s / 86400);
      else if (rawPt.review_days != null) mapped.review_days = rawPt.review_days;
      if (rawPt.result_s != null) mapped.result_min = Math.round(rawPt.result_s / 60);
      else if (rawPt.result_min != null) mapped.result_min = rawPt.result_min;
      if (rawPt.analyze_s != null) mapped.analyze_min = Math.round(rawPt.analyze_s / 60);
      else if (rawPt.analyze_min != null) mapped.analyze_min = rawPt.analyze_min;
      if (Object.keys(mapped).length > 0) {
        next.result.phase_timeouts = {
          ...next.result.phase_timeouts,
          ...mapped,
        };
      }
      for (const key of Object.keys(mapped)) {
        changedPaths.push(`result.phase_timeouts.${key}`);
      }
    }
  }

  return { next, changedPaths };
}
