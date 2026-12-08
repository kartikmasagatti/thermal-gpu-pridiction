import fs from 'node:fs';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import {
  MODEL_FEATURES,
  RUNTIME_TO_MODEL,
  WINDOWS_S,
  type FeatureKey,
} from './settings.ts';

interface XGBTree {
  left_children: number[];
  right_children: number[];
  split_indices: number[];
  split_conditions: number[];
  default_left: number[];
}

interface ParsedXGBModel {
  windowS: number;
  baseScore: number;
  trees: XGBTree[];
  featureNames: string[];
  numFeatures: number;
}

export interface PredictionOutput {
  prediction: number;
  feature_summary: Record<string, number>;
  inference_ms: number;
  window_s: number;
}

function parseBaseScore(raw: unknown): number {
  if (typeof raw === 'number' && Number.isFinite(raw)) {
    return raw;
  }
  if (typeof raw === 'string') {
    const cleaned = raw.trim().replace(/^\[/, '').replace(/\]$/, '').trim();
    const val = Number(cleaned);
    if (Number.isFinite(val)) return val;
  }
  throw new Error(`Invalid XGBoost base_score: ${String(raw)}`);
}

export class XGBoostEngine {
  private readonly modelRoot: string;
  private readonly models = new Map<number, ParsedXGBModel>();

  constructor(modelRoot: string) {
    this.modelRoot = modelRoot;
  }

  public loadAll(): { loaded_windows: number[] } {
    if (this.models.size === WINDOWS_S.length) {
      return { loaded_windows: [...WINDOWS_S] };
    }
    const missing: string[] = [];
    for (const windowS of WINDOWS_S) {
      if (this.models.has(windowS)) continue;
      const modelPath = path.join(
        this.modelRoot,
        `${windowS}s`,
        'XGBOOST',
        `model_a_${windowS}s_xgboost.json`
      );
      if (!fs.existsSync(modelPath)) {
        missing.push(modelPath);
        continue;
      }
      const rawJson = JSON.parse(fs.readFileSync(modelPath, 'utf-8'));
      const learner = rawJson?.learner;
      if (!learner) {
        throw new Error(`Could not load ${windowS}s model: missing learner object.`);
      }
      const featureNames: string[] = Array.isArray(learner.feature_names)
        ? learner.feature_names
        : [];
      if (
        featureNames.length > 0 &&
        (featureNames.length !== MODEL_FEATURES.length ||
          featureNames.some((n, idx) => n !== MODEL_FEATURES[idx]))
      ) {
        throw new Error(
          `${windowS}s model feature order mismatch: ${JSON.stringify(featureNames)}`
        );
      }
      const numFeatures = Number(learner?.learner_model_param?.num_feature ?? 0);
      if (numFeatures !== MODEL_FEATURES.length) {
        throw new Error(
          `${windowS}s model expects ${numFeatures} features, expected ${MODEL_FEATURES.length}.`
        );
      }
      const rawTrees = learner?.gradient_booster?.model?.trees;
      if (!Array.isArray(rawTrees) || rawTrees.length === 0) {
        throw new Error(`${windowS}s model contains no trees.`);
      }
      const trees: XGBTree[] = rawTrees.map((t: XGBTree) => ({
        left_children: t.left_children,
        right_children: t.right_children,
        split_indices: t.split_indices,
        split_conditions: t.split_conditions,
        default_left: t.default_left,
      }));
      const baseScore = parseBaseScore(learner?.learner_model_param?.base_score);
      this.models.set(windowS, {
        windowS,
        baseScore,
        trees,
        featureNames,
        numFeatures,
      });
    }
    if (missing.length > 0) {
      throw new Error('Missing trained model files:\n' + missing.join('\n'));
    }
    if (this.models.size !== WINDOWS_S.length) {
      throw new Error('Not all nine observation-window models loaded.');
    }
    return { loaded_windows: [...WINDOWS_S] };
  }

  public predict(
    buffer: readonly Record<string, number>[],
    windowS: number
  ): PredictionOutput {
    if (this.models.size !== WINDOWS_S.length) {
      this.loadAll();
    }
    const window = Math.trunc(windowS);
    const model = this.models.get(window);
    if (!model) {
      throw new Error(`No trained model for ${windowS} seconds.`);
    }
    if (!Array.isArray(buffer) || buffer.length < window) {
      throw new Error(
        `The ${window}s model requires ${window} one-second rows; received ${buffer?.length ?? 0}.`
      );
    }

    const windowRows = buffer.slice(-window);
    const summary: Record<string, number> = {};
    for (const [runtimeKey, modelKey] of Object.entries(RUNTIME_TO_MODEL) as [
      FeatureKey,
      string,
    ][]) {
      let sum = 0;
      let count = 0;
      for (const row of windowRows) {
        const val = Number(row[runtimeKey]);
        if (Number.isFinite(val)) {
          sum += val;
          count++;
        }
      }
      if (count === 0) {
        throw new Error(`No valid values for ${runtimeKey}.`);
      }
      summary[modelKey] = sum / count;
    }

    // XGBoost evaluates split conditions on float32 inputs
    const features = MODEL_FEATURES.map((name) => {
      const v = summary[name];
      if (!Number.isFinite(v)) {
        throw new Error('Non-finite feature value found.');
      }
      return Math.fround(v);
    });

    const started = performance.now();
    let score = model.baseScore;
    for (let t = 0; t < model.trees.length; t++) {
      const tree = model.trees[t];
      const left = tree.left_children;
      const right = tree.right_children;
      const splitIdx = tree.split_indices;
      const splitCond = tree.split_conditions;
      const defLeft = tree.default_left;
      let node = 0;
      while (left[node] !== -1) {
        const val = features[splitIdx[node]];
        if (Number.isNaN(val)) {
          node = defLeft[node] ? left[node] : right[node];
        } else if (val < splitCond[node]) {
          node = left[node];
        } else {
          node = right[node];
        }
      }
      score += splitCond[node];
    }
    const inferenceMs = performance.now() - started;

    return {
      prediction: score,
      feature_summary: summary,
      inference_ms: Math.round(inferenceMs * 1000) / 1000,
      window_s: window,
    };
  }
}
