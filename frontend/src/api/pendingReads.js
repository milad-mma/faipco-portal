// One entry per active session + URI. A write stops sharing; only a newer
// read of that URI supersedes the older answer. A session reset cancels all.
export function createPendingReads() {
  const pending = new Map();
  let batch = 0;
  return {
    clear() { pending.clear(); },
    detach() { batch++; },
    run(session, uri, read) {
      const key = JSON.stringify([session, uri]);
      const current = pending.get(key);
      if (current?.batch === batch) return current.promise;
      const entry = { batch };
      const validate = () => {
        if (pending.get(key) !== entry) {
          throw Object.assign(new Error("Superseded read"), { code: "ERR_CANCELED", __CANCEL__: true });
        }
      };
      entry.promise = read().then(value => {
        validate();
        return value;
      }, error => {
        validate();
        throw error;
      }).finally(() => {
        if (pending.get(key) === entry) pending.delete(key);
      });
      pending.set(key, entry);
      return entry.promise;
    },
  };
}
