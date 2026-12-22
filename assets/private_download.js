// Keep private documents in this tab. A real link supports the browser's
// "Save link as" action and WebViews that ignore detached link.click().
export default function ({parentElement, data}) {
  const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
  const offset = bytes.indexOf(10);
  const [label, filename, mime, hint] = JSON.parse(new TextDecoder().decode(bytes.subarray(0, offset)));
  const original = parentElement.querySelector('button');
  if (!original) return;
  // Streamlit may render a new value into an existing component before
  // unmounting it. Dispose the old link and its private URL first.
  original.releaseExport?.();
  original.hidden = true;
  const payload = bytes.subarray(offset + 1);
  const url = URL.createObjectURL(new Blob([payload], {type: mime}));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.textContent = label;
  link.title = hint;
  link.style.cssText = 'display:block;box-sizing:border-box;min-height:43px;padding:10px 17px;border:1px solid #cfdaea;border-radius:10px;background:white;color:#122b4b;text-decoration:none;text-align:center;cursor:pointer;font:500 16px/1.4 -apple-system,BlinkMacSystemFont,sans-serif';
  original.after(link);
  const preview = document.createElement('details');
  if (mime === 'text/markdown') {
    // A local copy fallback. No shared HTTP URL and no automatic clipboard access.
    const summary = document.createElement('summary');
    summary.textContent = '查看并复制报告全文';
    summary.style.cssText = 'cursor:pointer;font:14px/2 sans-serif;color:#24568b';
    const text = document.createElement('textarea');
    text.readOnly = true;
    text.setAttribute('aria-label', '报告全文（Markdown）');
    text.style.cssText = 'box-sizing:border-box;width:100%;height:240px;padding:8px;font:14px/1.6 sans-serif';
    text.value = new TextDecoder().decode(payload);
    text.onfocus = () => text.select();
    preview.append(summary, text);
    link.after(preview);
  }
  function dispose() {
    if (original.releaseExport !== dispose) return;
    delete original.releaseExport;
    link.remove();
    preview.remove();
    original.hidden = false;
    URL.revokeObjectURL(url);
  }
  original.releaseExport = dispose;
  return dispose;
}
