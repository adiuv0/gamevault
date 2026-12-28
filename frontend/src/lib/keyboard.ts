/** Leave browser shortcuts (Ctrl+H, Alt+Left) and typing in a field alone. */
export function isPlainShortcut(event: KeyboardEvent): boolean {
  const { target } = event;
  return !(event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey
    || (target instanceof HTMLElement
      && target.closest('input, textarea, select, [contenteditable="true"]')));
}
