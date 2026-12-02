import { useEffect, useId, useRef, type ReactNode } from "react";

export default function AdminDialog({ title, children, onClose, busy = false }: {
  title: string; children: ReactNode; onClose: () => void; busy?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const panel = dialog.current;
    const opener = document.activeElement;
    panel?.showModal();
    return () => {
      panel?.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);
  return <dialog ref={dialog} className="admin-editor-dialog" aria-labelledby={titleId} onCancel={(event) => {
    event.preventDefault();
    if (!busy) onClose();
  }}>
    <div className="admin-editor">
      <header className="admin-dialog-head"><h2 id={titleId} className="adm-sub">{title}</h2>
        <button className="admin-secondary" type="button" onClick={onClose} disabled={busy}>Закрыть</button>
      </header>
      {children}
    </div>
  </dialog>;
}
