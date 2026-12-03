import { useState } from "react";

export default function CopyScheduleDialog({ text, onClose }) {
  const [copied, setCopied] = useState(false);
  const [blocked, setBlocked] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setBlocked(false);
    } catch {
      setBlocked(true);
      setCopied(false);
    }
  }

  return (
    <form className="lens-dialog copy-dialog" role="dialog" aria-label="Copy schedule" onSubmit={(event) => { event.preventDefault(); copy(); }}>
      <header>
        <h2>Copy schedule</h2>
        <button type="button" className="btn" onClick={onClose}>Close</button>
      </header>
      <textarea readOnly aria-label="Schedule text" value={text} onFocus={(event) => event.target.select()} />
      <button type="submit" className="btn primary">{copied ? "Copied" : "Copy text"}</button>
      {blocked ? <p className="quiet">Browser clipboard access is blocked. Select the text and copy it.</p> : null}
    </form>
  );
}
