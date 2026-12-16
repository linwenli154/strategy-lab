// Only create a short-lived URL when the visitor actually clicks Download.
export default function ({parentElement, data}) {
  const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
  const offset = bytes.indexOf(10);
  const [label, filename, mime, hint] = JSON.parse(new TextDecoder().decode(bytes.subarray(0, offset)));
  const button = parentElement.querySelector("button");
  button.querySelector("span").textContent = label;
  button.title = hint;
  button.onclick = () => {
    const blob = new Blob([bytes.subarray(offset + 1)], {type: mime});
    const link = document.createElement("a");
    link.download = filename;
    link.href = URL.createObjectURL(blob);
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  return () => { button.onclick = null; };
}
