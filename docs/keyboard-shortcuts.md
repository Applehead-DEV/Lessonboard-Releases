# Lessonboard shortcut inventory and standardization plan

**Recommendation. Keep Ctrl+M for a new page.** PowerPoint for Windows uses it for a new slide, including from the middle of a deck. That matches Lessonboard’s insert-and-open behavior. For drawing and object manipulation, a whiteboard is the closer comparison. The recommendations below use published desktop bindings and task similarity. They do not represent a survey of user popularity. [PowerPoint shortcuts](https://support.microsoft.com/en-us/office/use-keyboard-shortcuts-to-create-powerpoint-presentations-ebb3d20e-dcd4-444f-a38e-bb5c5ed180f4) · [Excalidraw shortcut guide](https://github.com/excalidraw/excalidraw/blob/master/packages/excalidraw/components/HelpDialog.tsx)

## Current inventory

These are the shipped Linux defaults. Board actions → Keyboard shortcuts shows the active bindings, including personal changes. Plus/minus and number commands also accept the corresponding supported keypad keys.

| Area | Commands and bindings |
| --- | --- |
| Pages and import | Ctrl+M inserts and opens a blank page. Ctrl+O adds files as separate pages. Duplicate page is available in previews and can be assigned a key. Place on this page and page reordering have menu actions. |
| Navigation | Left or Page Up goes back. Right or Page Down goes forward. Up/Down navigates an open preview list. Delete with the pointer over that list removes its selected page. |
| Presentation | F11 or F toggles fullscreen. Esc exits after dismissing any active edit or interaction. Tab shows or hides presentation controls. |
| Board tools | V selects the pointer, P pen, E eraser, T text and S the last shape. Pan is assignable and starts unbound. |
| Colors and width | 1–6 select the pen and its color slot. C edits the current slot. Shift+= and Shift+minus on a US keyboard increase and decrease pen or eraser size by 1 px. Wheel or Ctrl+Shift+wheel over the page also changes that size. |
| Zoom and pan | Ctrl+= and Ctrl+minus zoom. Bare =/plus and minus also zoom, subject to the brush shortcuts. Ctrl+0 or 0 resets to the default 100% view for the current page. Ctrl+wheel and pinch zoom. Middle drag or two-finger translation pans. Enter applies a typed zoom, Esc cancels, and Tab leaves the field. |
| Selection and editing | Shift+click adds/removes an object. Delete removes the selection. Backspace also deletes a selected text box. Esc deselects or cancels placement. Shift while rotating snaps to 15°. During cropping, release or Enter applies and Esc cancels. |
| Clipboard and history | Ctrl+C copies a board selection, Ctrl+V pastes at the pointer or visible center, and Ctrl+Shift+V pastes in place. Text editing uses the native clipboard at the caret. Ctrl+Z undoes. Ctrl+Y or Ctrl+Shift+Z redoes. Ctrl+Shift+Delete clears page annotations. |
| Text and controls | Double-click/double-tap a text box to edit. Ctrl+B/I/U toggles bold/italic/underline. Enter inserts a newline or continues a list. Ctrl+Enter or Esc finishes text editing. Dialogs and focused controls retain their native navigation, including Enter/Esc and slider arrow, page, Home and End keys. |
| Lookup | F1 opens the searchable shortcut editor. Board actions also opens it with a mouse, touch or stylus. |

## Proposed defaults and missing actions

| Priority | Recommendation | Reason and scope |
| --- | --- | --- |
| 1 | Ctrl+D duplicates the selected objects on the board or the selected page when the thumbnail list has keyboard focus. | PowerPoint and Excalidraw use Ctrl+D for object duplication. Page duplication already exists. Object duplication needs a new command that preserves the system clipboard and takes one Undo step. |
| 1 | Ctrl+A selects all editable content on the current page. Ctrl+X cuts the selection. | Familiar desktop editing commands. At a text caret they act on text. Cut should remove the selection only after a successful copy. |
| 1 | H selects Pan. Holding Space while dragging temporarily pans and releasing Space returns to the previous tool. | Excalidraw uses both. The temporary gesture is particularly valuable when a wide page extends beyond a split window. Preserve middle-button drag. |
| 1 | Add [ and ] for smaller/larger pen or eraser. Keep Shift+minus/plus and wheel controls as aliases. | Krita documents bracket sizing. The current aliases remain useful on layouts where brackets require an extra modifier. |
| 2 | Enter edits a single selected text box. Arrow keys nudge selected objects and Shift+arrows nudge farther. | Excalidraw documents Enter for text editing. Use Page Up/Down for unconditional page navigation. Keep Left/Right page navigation when the canvas has no selection. Let text fields, sliders and the thumbnail list handle their own arrows first. |
| 2 | R selects square/rectangle, O circle/ellipse, A arrow. Keep S for the most recent shape and leave triangles in the picker. | Excalidraw uses R/O/A. Single letters should activate tools only on the canvas. Preserve the six existing color numbers for classroom use. |
| 2 | Make thumbnail keyboard focus visible. Delete should target a focused thumbnail or the canvas selection according to focus. | Today moving the mouse over the sidebar changes what Delete does. Focus should determine keyboard deletion and duplication consistently. |
| 3 | Consider Home/End for first/last page when navigating pages. Keep infrequent appearance controls in their menus. | Saves repeated paging on long lessons. Editing fields and focused sliders already need Home/End. |

Keep Ctrl+Shift+V for Paste in Place. Drawing editors differ here. Inkscape uses Ctrl+Alt+V. Lessonboard already has an established binding and users can now customize it. Keep F11 for the existing fullscreen action. Revisit F5/Shift+F5 only if Lessonboard introduces distinct “present from start” and “present from current page” actions. [Inkscape keyboard reference](https://inkscape.org/doc/keys.html)

## Rollout

1. **Available now:** searchable action lookup, conflict detection, replace/remove/reset, persistent personal bindings, and a menu entry for people without keyboards. The dialog is created on demand. Shortcut matching uses an in-memory dictionary.
2. **Proposed next:** implement duplicate selection, select all, cut and temporary pan. Then add the common defaults and brush aliases above. Preserve user overrides, including intentionally unassigned commands.
3. **Before changing arrows or Delete:** test keyboard focus in the canvas, previews, text editor and numeric fields. Verify clipboard integrity, Undo/Redo, and presentation mode. Test US and non-US layouts. Keep menu actions usable with touch and stylus.

Drawing comparisons are based on the projects’ own references. [Excalidraw](https://github.com/excalidraw/excalidraw/blob/master/packages/excalidraw/components/HelpDialog.tsx) · [Krita shortcuts for Photoshop users](https://docs.krita.org/en/user_manual/introduction_from_other_software/introduction_from_photoshop.html)
