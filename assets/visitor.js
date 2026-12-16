// New tabs never adopt a saved identity implicitly. Only the explicit return
// control can copy an opted-in credential into this tab before a reload.
export default function ({data, setStateValue}) {
  const name = "strategy-lab.guest.v1." + location.pathname;
  const marker = Symbol.for(name + ".document");
  let reply;
  try {
    const nav = performance.getEntriesByType("navigation")[0];
    let reloading = nav?.type === "reload";
    // The hosting page rebuilds its iframe on refresh. Chrome reports the new
    // frame as "navigate". Trust only a direct, same-origin parent reloading
    // this tab, and consume that signal once for this app in the new document.
    if (!window[marker] && nav?.type === "navigate" && window !== top && parent === top) {
      try {
        const resumed = Symbol.for(name + ".frameResumed");
        if (top.location.origin === location.origin && !top[resumed] &&
            top.performance.getEntriesByType("navigation")[0]?.type === "reload") {
          top[resumed] = true;
          reloading = true;
        }
      } catch {
        // A cross-origin host cannot authorize recovery.
      }
    }
    // sessionStorage can initially be copied from an opener. A new navigation
    // starts a separate visit. A reload or a reconnect in this document resumes.
    if (!window[marker] && !reloading) sessionStorage.removeItem(name);
    window[marker] = true;
    const previous = sessionStorage.getItem(name);
    if (data.rotate) {
      // Remove only this visit. A separate tab may remember another visitor.
      try {
        const key = name + ".return";
        const saved = JSON.parse(localStorage.getItem(key));
        if (saved && saved.token === previous) localStorage.removeItem(key);
      } catch {
        // A browser blocking durable storage can still support tab recovery.
      }
    }
    const token = !data.rotate && /^[a-f0-9]{64}$/.test(previous || "") ? previous : data.seed;
    sessionStorage.setItem(name, token);
    if (sessionStorage.getItem(name) !== token) throw new Error();
    // Distinguish an empty new tab on refresh from a pre-upgrade visitor.
    // The marker is only a storage hint. Restoring still requires the full
    // credential and authenticated decryption in the matching database.
    const hint = name + ".storage";
    if (token === data.seed) sessionStorage.setItem(hint, token.slice(-16));
    reply = {token, challenge:data.challenge, currentStore:sessionStorage.getItem(hint) === token.slice(-16)};
  } catch {
    reply = {blocked:true, challenge:data.challenge};
  }
  setStateValue("reply", reply);
}
