// New tabs never adopt a saved identity implicitly. Only the explicit return
// control can copy an opted-in credential into this tab before a reload.
export default function ({data, setStateValue}) {
  const name = "strategy-lab.guest.v1." + location.pathname;
  const marker = Symbol.for(name + ".document");
  let reply;
  try {
    const nav = performance.getEntriesByType("navigation")[0];
    let reloading = nav?.type === "reload";
    const binding = name + ".frameBinding";
    const slot = Symbol.for(binding);
    let hostFrame;
    let occupied = false;
    // A reconnect may replace the embedded app while its host document stays
    // alive. A copied tab can inherit sessionStorage but not the host marker.
    // Never put the visit credential in the parent or durable browser storage.
    if (window !== top && parent === top) {
      try {
        const resumed = Symbol.for(name + ".frameResumed");
        if (location.origin !== "null" && top.location.origin === location.origin && window.frameElement) {
          hostFrame = window.frameElement;
          const prior = top[slot];
          occupied = prior && prior.frame !== hostFrame && prior.frame.isConnected;
          if (!window[marker] && nav?.type === "navigate") {
            if (prior && (prior.frame === hostFrame || prior.frame.isConnected === false)) {
              reloading = sessionStorage.getItem(binding) === prior.challenge;
            } else if (!prior && !top[resumed] &&
                       top.performance.getEntriesByType("navigation")[0]?.type === "reload") {
              // A top-level refresh creates a new host document. Consume the
              // existing one-time refresh signal, including on older visits.
              top[resumed] = true;
              reloading = true;
            }
          }
        }
      } catch {
        hostFrame = undefined;
      }
    }
    if (occupied) {
      // Parallel frames in one tab share the same sessionStorage namespace.
      // Don't let a sibling adopt or replace the live frame's credential.
      setStateValue("reply", {blocked:true, challenge:data.challenge});
      return;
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
    if (hostFrame && /^[a-f0-9]{32}$/.test(data.challenge)) {
      try {
        sessionStorage.setItem(binding, data.challenge);
        top[slot] = {frame: hostFrame, challenge: data.challenge};
      } catch {
        // A host that disallows markers can still support normal refreshes.
      }
    }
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
