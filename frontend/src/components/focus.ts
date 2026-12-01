/** Put the keyboard focus on an element when it first appears (a dialog's safe button, the first field of a form).
 *  Used as `ref={focusOnMount}`. It is a fixed function, so React calls it once when the element is added and never steals focus on a re-render. */
export const focusOnMount = (el: HTMLElement | null) => { el?.focus(); };
