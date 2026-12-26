// Memory only. The epoch distinguishes successive logins, even A → B → A.
// Each key has its own identity so refreshing one list leaves other reads warm.
const store = new Map();
const inflight = new Map();
const versions = new Map();
let epoch = 0;
let owner = null;

export const cacheGeneration = () => epoch;

export function setCacheOwner(userId) {
  const next = userId ?? null;
  if (next === owner) return;
  owner = next;
  clearApiCache();
}

export function clearApiCache() {
  epoch++;
  store.clear();
  versions.clear();
  const old = [...inflight.values()];
  inflight.clear();
  for (const entry of old) entry.controller?.abort();
}

export function invalidateCache(...keys) {
  for (const key of keys) {
    versions.delete(key);
    store.delete(key);
    const old = inflight.get(key);
    inflight.delete(key);
    old?.controller?.abort();
  }
}

export function peekCache(key) {
  return store.get(key)?.data;
}

// Called after a successful mutation only. No polling, prefetch or global eviction.
const affected = {
  "leave-requests": ["leave:my", "dashboard:pendingLeaveCount"],
  loans: ["dashboard:pendingLoanCount"],
  advances: ["dashboard:pendingAdvanceCount"],
  certificates: ["dashboard:pendingCertificates"],
  feedback: ["dashboard:feedbackCounts"],
  notices: ["dashboard:notices", "dashboard:receiptUnread"],
  automation: ["dashboard:oa"],
};
export function invalidateAfterWrite(url) {
  if (/^\/leave-requests\/(?:sites\/[^/]+\/)?types(?:[/?]|$)/.test(url)) {
    invalidateCache("leave:types");
    return;
  }
  if (url?.startsWith("/employees/birthdays/") || url === "/employees/me/birthday-visibility") {
    invalidateCache("dashboard:birthdays");
  }
  const module = url?.split(/[/?]/, 2)[1];
  if (Object.hasOwn(affected, module)) invalidateCache(...affected[module]);
}

function read(key, fetcher, onData, { maxAgeMs = 0, signal }, binary) {
  if (signal?.aborted) return Promise.resolve(undefined);
  const generation = epoch;
  let revision = versions.get(key);
  if (!revision) {
    revision = {};
    versions.set(key, revision);
  }
  const valid = () => generation === epoch && versions.get(key) === revision;
  const hit = store.get(key);
  if (hit) {
    onData(hit.data, true);
    if (!valid() || signal?.aborted) return Promise.resolve(undefined);
    if (maxAgeMs && Date.now() - hit.at < maxAgeMs) return Promise.resolve(hit.data);
  }

  let entry = inflight.get(key);
  if (!entry) {
    const controller = binary ? new AbortController() : null;
    const active = () => valid() && !controller?.signal.aborted;
    const promise = Promise.resolve().then(() => {
      if (!active()) return undefined;
      return controller ? fetcher(controller.signal) : fetcher();
    }).then(data => {
      if (!active()) return undefined;
      if (data !== undefined) store.set(key, { data, at: Date.now() });
      return data;
    }).finally(() => {
      if (inflight.get(key) === entry) inflight.delete(key);
    });
    entry = { controller, promise, subscribers: 0 };
    inflight.set(key, entry);
  }

  const live = () => valid() && !signal?.aborted && !entry.controller?.signal.aborted;
  const result = entry.promise.then(data => {
    if (!live() || data === undefined) return undefined;
    onData(data, false);
    return data;
  }, error => {
    if (live()) throw error;
    return undefined;
  });
  // JSON readers share a single request even across a quick unmount/remount.
  if (!entry.controller) return result;
  entry.subscribers++;
  let detached = false;
  const detach = () => {
    if (detached) return;
    detached = true;
    signal?.removeEventListener("abort", detach);
    if (--entry.subscribers === 0 && inflight.get(key) === entry) {
      inflight.delete(key);
      entry.controller.abort();
    }
  };
  signal?.addEventListener("abort", detach, { once: true });
  return result.finally(detach);
}

export function swr(key, fetcher, onData, options = {}) {
  return read(key, fetcher, onData, options, false);
}

export function swrAbortable(key, fetcher, onData, options = {}) {
  return read(key, fetcher, onData, options, true);
}
