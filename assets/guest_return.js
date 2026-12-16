// Only an explicit opt-in on a personal browser persists a return credential.
// The server still checks the visitor and absolute expiry on every restore.
export default function ({parentElement, data}) {
  const name = "strategy-lab.guest.v1." + location.pathname;
  const key = name + ".return";
  const view = parentElement.querySelector(".visitor-return");
  const label = view.querySelector("label");
  const check = view.querySelector("input");
  const restore = view.querySelector(".restore");
  const forget = view.querySelector(".forget");
  const note = view.querySelector("small");
  const valid = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
  let timer;

  function read() {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    let saved;
    try { saved = JSON.parse(raw); } catch { /* Discard malformed records. */ }
    if (valid(saved?.token) && Number.isSafeInteger(saved.expires) &&
        saved.expires * 1000 > Date.now()) return saved;
    localStorage.removeItem(key);
    return null;
  }

  function unavailable() {
    label.hidden = restore.hidden = forget.hidden = true;
    view.hidden = !data.expires;
    note.textContent = "此浏览器无法记住访问，请保留当前标签页。";
  }

  function render() {
    clearTimeout(timer);
    try {
      const current = sessionStorage.getItem(name);
      if (!valid(current)) return unavailable();
      const saved = read();
      const hasProjects = data.expires * 1000 > Date.now();
      label.hidden = !hasProjects;
      check.checked = saved?.token === current;
      restore.hidden = forget.hidden = hasProjects || !saved;
      view.hidden = label.hidden && restore.hidden;
      if (hasProjects) {
        note.textContent = check.checked
          ? "使用此浏览器的人都能恢复项目。取消勾选可关闭找回，保存期限不延长。"
          : (saved ? "勾选将替换上次记住的访问。请勿在共享电脑开启。"
                   : "共享电脑请勿开启，使用此浏览器的人都能恢复项目。");
      } else {
        note.textContent = "恢复会重新打开工作区，未提交的输入将丢失。";
      }
      if (hasProjects && !navigator.onLine) {
        note.textContent = "网络已断开，请保留当前页面，联网后再操作。此时刷新可能丢失临时访问。共享电脑请勿开启找回。";
      }
      if (saved) {
        timer = setTimeout(render, Math.min(86400000, saved.expires * 1000 - Date.now() + 1));
      }
      const remove = () => {
        // A second tab could have replaced the record since it was displayed.
        if (saved && read()?.token === saved.token) localStorage.removeItem(key);
      };
      check.onchange = () => {
        try {
          if (check.checked) {
            if (data.expires * 1000 <= Date.now() || current !== sessionStorage.getItem(name)) return render();
            localStorage.setItem(key, JSON.stringify({token: current, expires: data.expires}));
            if (read()?.token !== current) return unavailable();
          } else if (saved?.token === current) remove();
          render();
        } catch { unavailable(); }
      };
      forget.onclick = () => {
        try { remove(); render(); } catch { unavailable(); }
      };
      restore.onclick = () => {
        try {
          if (!saved || saved.token !== read()?.token || data.expires) return render();
          sessionStorage.setItem(name, saved.token);
          if (sessionStorage.getItem(name) !== saved.token) return unavailable();
          location.reload();
        } catch { unavailable(); }
      };
    } catch { unavailable(); }
  }

  const storageChanged = event => {
    if (event.key === key || event.key === null) render();
  };
  window.addEventListener("storage", storageChanged);
  window.addEventListener("offline", render);
  window.addEventListener("online", render);
  render();
  return () => {
    window.removeEventListener("storage", storageChanged);
    window.removeEventListener("offline", render);
    window.removeEventListener("online", render);
    clearTimeout(timer);
    check.onchange = forget.onclick = restore.onclick = null;
  };
}
