// Share only concurrent JSON reads. Responses are discarded on settlement.
// Writes invalidate both when dispatched and when they finish.
export function createPendingReads() {
  const pending = new Map();
  return {
    clear() { pending.clear(); },
    run(session, uri, read) {
      const key = JSON.stringify([session, uri]);
      const current = pending.get(key);
      if (current) return current;
      const promise = read().finally(() => {
        if (pending.get(key) === promise) pending.delete(key);
      });
      pending.set(key, promise);
      return promise;
    },
  };
}
