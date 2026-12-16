// New tabs never adopt a saved identity implicitly. Only the explicit return
// control can copy an opted-in credential into this tab before a reload.
export default function ({data, setStateValue}) {
  const name = "strategy-lab.guest.v1." + location.pathname;
  const marker = Symbol.for(name + ".document");
  let reply;
  try {
    const nav = performance.getEntriesByType("navigation")[0];
    // sessionStorage can initially be copied from an opener. A new navigation
    // starts a separate visit. A reload or a reconnect in this document resumes.
    if (!window[marker] && nav?.type !== "reload") sessionStorage.removeItem(name);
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
    reply = {token, challenge:data.challenge};
  } catch {
    reply = {blocked:true, challenge:data.challenge};
  }
  setStateValue("reply", reply);
}
