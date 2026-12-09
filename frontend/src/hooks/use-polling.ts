/**
 * Polling helper used across the eval pages (实验列表 / 实验主页 / Run 详情).
 *
 * Design constraints:
 * - Pause when the tab is hidden; resume + immediate fetch on visible.
 * - Stop automatically when ``shouldPoll()`` returns false (terminal state).
 * - Expose ``pull()`` so write actions (cancel / regenerate / start-run) can
 *   force an immediate refresh and re-evaluate the polling condition.
 * - Resilient to fetcher rejections — log and continue ticking.
 */
import { onBeforeUnmount, onMounted, ref, watchEffect, type Ref } from 'vue';

export interface UsePollingOptions<T> {
  /** Async fetcher. Resolved value is passed to ``onData``. */
  fetcher: () => Promise<T>;
  /** Whether to keep ticking. Returning ``false`` stops the loop. */
  shouldPoll: () => boolean;
  /** Interval in ms between ticks. Defaults to 5000. */
  interval?: number;
  /** Pause when ``document.hidden``. Defaults to true. */
  pauseWhenHidden?: boolean;
  /** Receive each successful tick's payload. */
  onData?: (data: T) => void;
  /** Optional error sink — defaults to ``console.warn``. */
  onError?: (err: unknown) => void;
}

export interface UsePollingHandle {
  /** True while a polling cycle is currently active. */
  active: Ref<boolean>;
  /** Force an immediate fetch + restart the timer. */
  pull: () => Promise<void>;
  /** Stop the loop early. Idempotent. */
  stop: () => void;
}

export function usePolling<T>(opts: UsePollingOptions<T>): UsePollingHandle {
  const interval = opts.interval ?? 5000;
  const pauseWhenHidden = opts.pauseWhenHidden ?? true;
  const active = ref(false);

  let timer: ReturnType<typeof setTimeout> | null = null;
  let cancelled = false;
  let inFlight = false;

  const clearTimer = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const tick = async () => {
    if (cancelled) return;
    if (pauseWhenHidden && typeof document !== 'undefined' && document.hidden) {
      // Skip this tick — the visibility listener will resume.
      return;
    }
    if (!opts.shouldPoll()) {
      active.value = false;
      return;
    }
    if (inFlight) return; // Coalesce overlapping ticks.

    inFlight = true;
    try {
      const data = await opts.fetcher();
      if (!cancelled && opts.onData) {
        opts.onData(data);
      }
    } catch (err) {
      if (opts.onError) opts.onError(err);
      else console.warn('[usePolling] fetcher rejected', err);
    } finally {
      inFlight = false;
    }
  };

  const schedule = () => {
    clearTimer();
    if (cancelled) return;
    if (!opts.shouldPoll()) {
      active.value = false;
      return;
    }
    active.value = true;
    timer = setTimeout(async () => {
      await tick();
      schedule();
    }, interval);
  };

  const pull = async () => {
    await tick();
    schedule();
  };

  const stop = () => {
    cancelled = true;
    clearTimer();
    active.value = false;
  };

  const onVisibility = () => {
    if (cancelled) return;
    if (document.hidden) {
      clearTimer();
      active.value = false;
      return;
    }
    // Tab became visible — pull immediately, then resume normal cadence.
    void pull();
  };

  onMounted(() => {
    if (pauseWhenHidden && typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibility);
    }
    // Lazy-evaluate ``shouldPoll`` — callers commonly wire it to a ref that
    // becomes truthy only after their initial fetch completes. ``watchEffect``
    // re-runs ``schedule`` whenever the ref-deps change.
    watchEffect(() => {
      schedule();
    });
  });

  onBeforeUnmount(() => {
    stop();
    if (pauseWhenHidden && typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisibility);
    }
  });

  return { active, pull, stop };
}
